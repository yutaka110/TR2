#include "DiagnosticJournal.h"
#include "UdpReceiver.h"
#include "FeedbackSequenceWindow.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <vector>

namespace net {
namespace {

    constexpr uint64_t kDefaultFreshnessDropThresholdUs = 120000;
    constexpr uint64_t kRecoveryFreshnessSlackUs = 10000;
    constexpr uint64_t kMinimumRecoveryExpireUs = 40000;
    constexpr uint32_t kDefaultJitterBufferTargetDelayMs = 0;

    uint32_t DefaultJitterBufferTargetDelayMs() {
        char text[64]{};
        const DWORD length = GetEnvironmentVariableA(
            "RNVP_JITTER_TARGET_DELAY_MS",
            text,
            static_cast<DWORD>(sizeof(text)));
        if (length == 0 || length >= sizeof(text)) {
            return kDefaultJitterBufferTargetDelayMs;
        }

        char* end = nullptr;
        const long value = strtol(text, &end, 10);
        if (end == text || value < 0) {
            return kDefaultJitterBufferTargetDelayMs;
        }

        return static_cast<uint32_t>((std::min<long>)(value, 200));
    }

    uint64_t FreshnessDropThresholdUs() {
        static const uint64_t thresholdUs = []() {
            char text[64]{};
            const DWORD length = GetEnvironmentVariableA(
                "RNVP_FRESHNESS_DROP_THRESHOLD_MS",
                text,
                static_cast<DWORD>(sizeof(text)));
            if (length == 0 || length >= sizeof(text)) {
                return kDefaultFreshnessDropThresholdUs;
            }

            char* end = nullptr;
            const double valueMs = strtod(text, &end);
            if (end == text || valueMs <= 0.0) {
                return kDefaultFreshnessDropThresholdUs;
            }

            return static_cast<uint64_t>(valueMs * 1000.0);
        }();
        return thresholdUs;
    }

    uint64_t NackRecoveryExpireUs() {
        const uint64_t thresholdUs = FreshnessDropThresholdUs();
        if (thresholdUs <= kRecoveryFreshnessSlackUs + kMinimumRecoveryExpireUs) {
            return (std::max)(kMinimumRecoveryExpireUs, thresholdUs / 2);
        }

        return thresholdUs - kRecoveryFreshnessSlackUs;
    }

    uint64_t NackInitialDeadlineUs(uint64_t defaultDeadlineUs) {
        const uint64_t recoveryExpireUs = NackRecoveryExpireUs();
        if (recoveryExpireUs <= kRecoveryFreshnessSlackUs) {
            return recoveryExpireUs / 2;
        }

        return (std::min)(
            defaultDeadlineUs,
            recoveryExpireUs - kRecoveryFreshnessSlackUs);
    }

    bool DynamicNackDeadlineEnabled() {
        static const bool enabled = []() {
            char text[16]{};
            const DWORD length = GetEnvironmentVariableA(
                "RNVP_DYNAMIC_NACK_DEADLINE",
                text,
                static_cast<DWORD>(sizeof(text)));
            if (length == 0 || length >= sizeof(text)) {
                return true;
            }

            return text[0] != '0';
        }();
        return enabled;
    }

} // namespace

    UdpReceiver::UdpReceiver()
        : reassembler_(&stats_)
        , jitterBuffer_(DefaultJitterBufferTargetDelayMs(), 8) {
    }

    UdpReceiver::~UdpReceiver() {
        Stop();
    }

    bool UdpReceiver::Start(uint16_t listenPort, bool loopbackOnly, bool orderedDecodeQueue) {
        if (running_) {
            return true;
        }

        orderedDecodeQueue_=orderedDecodeQueue;
        WSADATA wsaData{};
        int wsaResult = WSAStartup(MAKEWORD(2, 2), &wsaData);
        if (wsaResult != 0) {
            net::DiagnosticStderr() << "[UdpReceiver] WSAStartup failed: " << wsaResult << "\n";
            return false;
        }

        socket_ = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
        if (socket_ == INVALID_SOCKET) {
            net::DiagnosticStderr() << "[UdpReceiver] socket failed: " << WSAGetLastError() << "\n";
            WSACleanup();
            return false;
        }

        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(listenPort);
        addr.sin_addr.s_addr = htonl(loopbackOnly ? INADDR_LOOPBACK : INADDR_ANY);

        if (bind(socket_, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR) {
            net::DiagnosticStderr() << "[UdpReceiver] bind failed: " << WSAGetLastError() << "\n";
            closesocket(socket_);
            socket_ = INVALID_SOCKET;
            WSACleanup();
            return false;
        }

        int addressBytes=sizeof(addr);
        if(getsockname(socket_,reinterpret_cast<sockaddr*>(&addr),&addressBytes)==SOCKET_ERROR) {
            closesocket(socket_); socket_=INVALID_SOCKET; WSACleanup(); return false;
        }
        boundPort_=ntohs(addr.sin_port);
        if(orderedDecodeQueue_) {
            const int bytes=4*1024*1024;
            if(setsockopt(socket_,SOL_SOCKET,SO_RCVBUF,reinterpret_cast<const char*>(&bytes),sizeof(bytes))==SOCKET_ERROR) {
                closesocket(socket_);socket_=INVALID_SOCKET;WSACleanup();return false;
            }
        }
        int bufferOptionBytes=sizeof(receiveBufferBytes_);
        getsockopt(socket_,SOL_SOCKET,SO_RCVBUF,reinterpret_cast<char*>(&receiveBufferBytes_),&bufferOptionBytes);
        const DWORD receiveTimeoutMs = orderedDecodeQueue_ ? 0 : 10;
        setsockopt(
            socket_,
            SOL_SOCKET,
            SO_RCVTIMEO,
            reinterpret_cast<const char*>(&receiveTimeoutMs),
            sizeof(receiveTimeoutMs)
        );

        running_ = true;
        receiveThread_ = std::thread(&UdpReceiver::ReceiveLoop, this);

        return true;
    }

    void UdpReceiver::Stop() {
        if (!running_ && socket_ == INVALID_SOCKET) {
            return;
        }

        running_ = false;
        frameQueueCondition_.notify_all();

        if (socket_ != INVALID_SOCKET) {
            shutdown(socket_, SD_BOTH);
            closesocket(socket_);
            socket_ = INVALID_SOCKET;
        }

        if (receiveThread_.joinable()) {
            receiveThread_.join();
        }

        if(comparisonCommon_)reassembler_.Clear();
        WSACleanup();
    }

    bool UdpReceiver::IsRunning() const {
        return running_;
    }

    bool UdpReceiver::TryPopFrame(CompletedFrame& outFrame) {
        return TryPopFrameInternal(outFrame, true);
    }

    bool UdpReceiver::WaitPopFrame(
        CompletedFrame& outFrame,
        uint32_t timeoutMs
    ) {
        if (TryPopFrameInternal(outFrame, false)) {
            return true;
        }

        {
            std::unique_lock<std::mutex> lock(frameQueueMutex_);
            frameQueueCondition_.wait_for(
                lock,
                std::chrono::milliseconds(timeoutMs),
                [&]() {
                    return !completedFrames_.empty() || !running_.load();
                });
        }

        return TryPopFrameInternal(outFrame, true);
    }

    bool UdpReceiver::TryPopFrameInternal(
        CompletedFrame& outFrame,
        bool recordEmptyPoll
    ) {
        const uint64_t nowUs = NowMicroseconds();
        DrainReadyJitterBuffer(nowUs);

        bool emptyPoll = false;
        bool poppedFrame = false;
        uint32_t queueSizeAfterPop = 0;
        uint32_t droppedByDeadline = 0;

        {
            std::lock_guard<std::mutex> lock(frameQueueMutex_);

            while (!completedFrames_.empty() &&
                IsFramePastReceiverSafetyDeadline(
                    completedFrames_.front(),
                    nowUs)) {
                completedFrames_.pop_front();
                droppedByDeadline++;
            }

            if (completedFrames_.empty()) {
                if (recordEmptyPoll) {
                    completedQueueEmptyPolls_++;
                }
                emptyPoll = true;
            }
            else {
                outFrame = std::move(completedFrames_.front());
                completedFrames_.pop_front();
                completedQueuePops_++;
                completedQueueLastPopUs_ = nowUs;
                queueSizeAfterPop =
                    static_cast<uint32_t>(completedFrames_.size());
                poppedFrame = true;
            }
        }

        if (droppedByDeadline > 0) {
            stats_.OnDeadlineDroppedFrames(droppedByDeadline);
        }

        if (emptyPoll && recordEmptyPoll) {
            stats_.OnCompletedQueueEmptyPoll();
            return false;
        }

        if (emptyPoll) {
            return false;
        }

        if (poppedFrame) {
            stats_.OnCompletedQueuePop(queueSizeAfterPop);
        }

        return poppedFrame;
    }

    NetworkStatsSnapshot UdpReceiver::GetStats() const {
        return stats_.GetSnapshot();
    }

    void UdpReceiver::ResetStats() {
        stats_.Reset();
        reassembler_.Clear();
        jitterBuffer_.Clear();
        hasLastRnvpDataAddr_ = false;
        lastRnvpDataAddr_ = sockaddr_in{};
        consecutiveIncompleteFrames_ = 0;
        lastKeyFrameRequestUs_ = 0;
        {
            std::lock_guard<std::mutex> lock(keyFrameRequestMutex_);
            pendingKeyFrameRequest_ = {};
        }
        pendingTransportFeedback_.clear();
        hasLastTransportFeedbackSequence_ = false;
        lastTransportFeedbackSequence_ = 0;
        transportFeedbackSequence_ = 1;
        lastTransportFeedbackSendUs_ = 0;

        std::lock_guard<std::mutex> lock(frameQueueMutex_);
        while (!completedFrames_.empty()) {
            completedFrames_.pop_front();
        }
        completedQueueLastPushUs_ = 0;
        completedQueueLastPopUs_ = 0;
        completedQueuePushes_ = 0;
        completedQueuePops_ = 0;
        completedQueueEmptyPolls_ = 0;
        frameQueueCondition_.notify_all();
    }

    void UdpReceiver::SetJitterBufferTargetDelayMs(uint32_t delayMs) {
        jitterBuffer_.SetTargetDelayMs(delayMs);

        stats_.OnJitterBufferUpdated(
            jitterBuffer_.GetBufferedFrameCount(),
            jitterBuffer_.GetTargetDelayMs()
        );
    }

    uint32_t UdpReceiver::GetJitterBufferTargetDelayMs() const {
        return jitterBuffer_.GetTargetDelayMs();
    }

    void UdpReceiver::SetJitterBufferAutoModeEnabled(bool enabled) {
        jitterBufferAutoModeEnabled_.store(enabled);

        if (!enabled) {
            stats_.OnJitterBufferAutoModeUpdated(
                false,
                jitterBuffer_.GetTargetDelayMs()
            );
            return;
        }

        lastJitterAutoUpdateUs_.store(0);

        stats_.OnJitterBufferAutoModeUpdated(
            true,
            jitterBuffer_.GetTargetDelayMs()
        );
    }

    bool UdpReceiver::IsJitterBufferAutoModeEnabled() const {
        return jitterBufferAutoModeEnabled_.load();
    }

    void UdpReceiver::NotifyDecodeFrame() {
        stats_.OnDecodeFrame();
    }

    void UdpReceiver::NotifyDisplayFrame() {
        stats_.OnDisplayFrame();
    }

    void UdpReceiver::RequestKeyFrame(
        uint32_t frameId,
        const char* reason,
        bool syncRisk
    ) {
        const uint64_t nowUs = NowMicroseconds();
        if (!hasLastRnvpDataAddr_) {
            stats_.OnH264ReceiverKeyFrameRequest(
                reason,
                false,
                syncRisk);
            return;
        }

        RequestKeyFrameInternal(
            frameId,
            reason,
            syncRisk,
            nowUs,
            lastRnvpDataAddr_);
    }

    UdpReceiver::KeyFrameRequestPriority
    UdpReceiver::ClassifyKeyFrameRequest(
        const char* reason,
        bool syncRisk
    ) const {
        const std::string reasonText =
            reason != nullptr ? reason : "unknown";
        if (reasonText == "payload-header-failure" ||
            reasonText == "au-invalid" ||
            reasonText == "init-wait-idr" ||
            reasonText == "waiting-for-idr" ||
            reasonText == "decode-failure") {
            return KeyFrameRequestPriority::HardSyncLoss;
        }

        if (syncRisk ||
            reasonText == "stale-after-decode") {
            return KeyFrameRequestPriority::SyncRisk;
        }

        if (reasonText == "deadline-expired" ||
            reasonText == "deadline-nack-missing" ||
            reasonText == "missing-ack") {
            return KeyFrameRequestPriority::Recovery;
        }

        return KeyFrameRequestPriority::Noise;
    }

    bool UdpReceiver::IsHigherPriorityKeyFrameRequest(
        KeyFrameRequestPriority lhs,
        KeyFrameRequestPriority rhs
    ) const {
        return static_cast<int>(lhs) > static_cast<int>(rhs);
    }

    void UdpReceiver::RequestKeyFrameInternal(
        uint32_t frameId,
        const char* reason,
        bool syncRisk,
        uint64_t nowUs,
        const sockaddr_in& toAddr
    ) {
        const std::string reasonText =
            reason != nullptr ? reason : "unknown";
        const KeyFrameRequestPriority priority =
            ClassifyKeyFrameRequest(reason, syncRisk);
        bool sendNow = false;
        uint32_t sendFrameId = frameId;
        std::string sendReason = reasonText;
        bool sendSyncRisk = syncRisk;
        sockaddr_in sendAddr = toAddr;

        {
            std::lock_guard<std::mutex> lock(keyFrameRequestMutex_);
            const bool cooldownElapsed =
                lastKeyFrameRequestUs_ == 0 ||
                nowUs > lastKeyFrameRequestUs_ + kKeyFrameRequestCooldownUs;

            if (cooldownElapsed) {
                if (pendingKeyFrameRequest_.active &&
                    (IsHigherPriorityKeyFrameRequest(
                            pendingKeyFrameRequest_.priority,
                            priority) ||
                        (pendingKeyFrameRequest_.priority == priority &&
                            pendingKeyFrameRequest_.lastRequestUs <= nowUs))) {
                    sendFrameId = pendingKeyFrameRequest_.frameId;
                    sendReason = pendingKeyFrameRequest_.reason;
                    sendSyncRisk = pendingKeyFrameRequest_.syncRisk;
                    sendAddr = pendingKeyFrameRequest_.toAddr;
                }
                pendingKeyFrameRequest_ = {};
                lastKeyFrameRequestUs_ = nowUs;
                sendNow = true;
            }
            else if (!pendingKeyFrameRequest_.active ||
                IsHigherPriorityKeyFrameRequest(
                    priority,
                    pendingKeyFrameRequest_.priority)) {
                pendingKeyFrameRequest_.active = true;
                pendingKeyFrameRequest_.frameId = frameId;
                pendingKeyFrameRequest_.reason = reasonText;
                pendingKeyFrameRequest_.syncRisk = syncRisk;
                pendingKeyFrameRequest_.priority = priority;
                pendingKeyFrameRequest_.firstRequestUs =
                    pendingKeyFrameRequest_.firstRequestUs == 0
                    ? nowUs
                    : pendingKeyFrameRequest_.firstRequestUs;
                pendingKeyFrameRequest_.lastRequestUs = nowUs;
                pendingKeyFrameRequest_.coalescedCount++;
                pendingKeyFrameRequest_.toAddr = toAddr;
                stats_.OnH264ReceiverKeyFrameRequest(
                    reasonText.c_str(),
                    false,
                    syncRisk);
            }
            else {
                pendingKeyFrameRequest_.lastRequestUs = nowUs;
                pendingKeyFrameRequest_.coalescedCount++;
            }
        }

        if (sendNow) {
            SendKeyFrameRequestNow(
                sendFrameId,
                sendReason.c_str(),
                sendSyncRisk,
                nowUs,
                sendAddr);
        }
    }

    void UdpReceiver::FlushPendingKeyFrameRequest(uint64_t nowUs) {
        bool sendNow = false;
        uint32_t sendFrameId = 0;
        std::string sendReason;
        bool sendSyncRisk = false;
        sockaddr_in sendAddr{};

        {
            std::lock_guard<std::mutex> lock(keyFrameRequestMutex_);
            const bool cooldownElapsed =
                pendingKeyFrameRequest_.active &&
                (lastKeyFrameRequestUs_ == 0 ||
                    nowUs > lastKeyFrameRequestUs_ +
                        kKeyFrameRequestCooldownUs);
            if (!cooldownElapsed) {
                return;
            }

            sendFrameId = pendingKeyFrameRequest_.frameId;
            sendReason = pendingKeyFrameRequest_.reason;
            sendSyncRisk = pendingKeyFrameRequest_.syncRisk;
            sendAddr = pendingKeyFrameRequest_.toAddr;
            pendingKeyFrameRequest_ = {};
            lastKeyFrameRequestUs_ = nowUs;
            sendNow = true;
        }

        if (sendNow) {
            SendKeyFrameRequestNow(
                sendFrameId,
                sendReason.c_str(),
                sendSyncRisk,
                nowUs,
                sendAddr);
        }
    }

    void UdpReceiver::SendKeyFrameRequestNow(
        uint32_t frameId,
        const char* reason,
        bool syncRisk,
        uint64_t nowUs,
        const sockaddr_in& toAddr
    ) {
        RnvpHeaderV1 header{};
        header.streamId = 1;
        header.frameId = frameId;
        SendRnvpControl(
            header,
            ControlCommand::RequestKeyFrame,
            frameId,
            toAddr);
        lastKeyFrameRequestUs_ = nowUs;
        stats_.OnH264ReceiverKeyFrameRequest(reason, true, syncRisk);
    }

    void UdpReceiver::PushCompletedFrameToJitterBuffer(
        CompletedFrame&& frame,
        uint64_t nowUs
    ) {
        if(completedObserver_)completedObserver_(frame);
        const auto incomingFrame=frame.frameId,incomingStream=frame.streamId;
        UpdateJitterBufferAutoMode(nowUs);

        JitterBufferResult result =
            jitterBuffer_.PushFrame(std::move(frame));
        if(result.incomingOlderThanReleasedFrame&&completedRejectionObserver_)
            completedRejectionObserver_(incomingFrame,incomingStream,result.incomingOlderThanReleasedFrame);

        if (result.droppedFrames > 0) {
            stats_.OnJitterBufferDropped(result.droppedFrames);

            for (uint32_t i = 0; i < result.droppedFrames; ++i) {
                stats_.OnDroppedFrame();
            }
        }

        stats_.OnJitterBufferUpdated(
            result.bufferedFrames,
            result.targetDelayMs
        );

        const uint32_t deadlineDrops =
            jitterBuffer_.DropExpiredFrames(nowUs, kReceiverSafetyExpireUs);

        if (deadlineDrops > 0) {
            stats_.OnDeadlineDroppedFrames(deadlineDrops);
        }

        DrainReadyJitterBuffer(nowUs);
    }

    void UdpReceiver::DrainReadyJitterBuffer(uint64_t nowUs) {
        // Receive and decode workers can both drain. Preserve pop-to-push order.
        std::lock_guard<std::mutex> drainLock(readyDrainMutex_);
        CompletedFrame readyFrame;
        uint32_t releasedFramesThisDrain = 0;

        const uint32_t deadlineDrops =
            jitterBuffer_.DropExpiredFrames(nowUs, kReceiverSafetyExpireUs);

        if (deadlineDrops > 0) {
            stats_.OnDeadlineDroppedFrames(deadlineDrops);
        }

        while (jitterBuffer_.TryPopReadyFrame(nowUs, readyFrame)) {
            stats_.OnJitterBufferReleased();

            if (IsFramePastReceiverSafetyDeadline(readyFrame, nowUs)) {
                stats_.OnDeadlineDroppedFrames(1);
                readyFrame = CompletedFrame{};
                continue;
            }

            uint32_t droppedByOutputQueue = 0;
            uint32_t queueSizeBeforeDrop = 0;
            uint32_t queueSizeAfterPush = 0;
            double completedQueuePopAgeMs = 0.0;
            double completedQueuePushIntervalMs = 0.0;
            double oldestDroppedAgeMs = 0.0;
            bool shouldNotifyCompletedQueue = false;
            const double newestFrameAgeMs =
                CalculateFrameAgeMs(readyFrame, nowUs);
            const char* outputDropReason =
                releasedFramesThisDrain > 0
                ? "jitter-burst-release"
                : "renderer-lag";

            {
                std::lock_guard<std::mutex> lock(frameQueueMutex_);

                queueSizeBeforeDrop =
                    static_cast<uint32_t>(completedFrames_.size());
                completedQueuePopAgeMs =
                    completedQueueLastPopUs_ != 0 &&
                    nowUs >= completedQueueLastPopUs_
                    ? static_cast<double>(
                        nowUs - completedQueueLastPopUs_) / 1000.0
                    : 0.0;
                completedQueuePushIntervalMs =
                    completedQueueLastPushUs_ != 0 &&
                    nowUs >= completedQueueLastPushUs_
                    ? static_cast<double>(
                        nowUs - completedQueueLastPushUs_) / 1000.0
                    : 0.0;

                while (!orderedDecodeQueue_ && !completedFrames_.empty()) {
                    oldestDroppedAgeMs =
                        (std::max)(
                            oldestDroppedAgeMs,
                            CalculateFrameAgeMs(completedFrames_.front(), nowUs)
                        );
                    completedFrames_.pop_front();
                    droppedByOutputQueue++;
                }

                while (completedFrames_.size() >= (orderedDecodeQueue_ ? 32u : kMaxQueuedFrames)) {
                    oldestDroppedAgeMs =
                        (std::max)(
                            oldestDroppedAgeMs,
                            CalculateFrameAgeMs(completedFrames_.front(), nowUs)
                        );
                    completedFrames_.pop_front();
                    droppedByOutputQueue++;
                }

                completedFrames_.push_back(std::move(readyFrame));
                completedQueuePushes_++;
                completedQueueLastPushUs_ = nowUs;
                queueSizeAfterPush =
                    static_cast<uint32_t>(completedFrames_.size());
                shouldNotifyCompletedQueue = true;
            }

            if (shouldNotifyCompletedQueue) {
                frameQueueCondition_.notify_one();
            }

            stats_.OnCompletedQueuePush(
                queueSizeAfterPush,
                completedQueuePopAgeMs,
                completedQueuePushIntervalMs
            );

            if (droppedByOutputQueue > 0) {
                stats_.OnOutputQueueDropEvent(
                    droppedByOutputQueue,
                    queueSizeBeforeDrop,
                    oldestDroppedAgeMs,
                    newestFrameAgeMs,
                    outputDropReason,
                    completedQueuePopAgeMs,
                    completedQueuePushIntervalMs
                );
            }

            releasedFramesThisDrain++;

            stats_.OnJitterBufferUpdated(
                jitterBuffer_.GetBufferedFrameCount(),
                jitterBuffer_.GetTargetDelayMs()
            );

            readyFrame = CompletedFrame{};
        }
    }

    bool UdpReceiver::IsFramePastReceiverSafetyDeadline(
        const CompletedFrame& frame,
        uint64_t nowUs
    ) const {
        uint64_t baseTimeUs = frame.sendTimeUs;

        if (baseTimeUs == 0 || nowUs < baseTimeUs) {
            baseTimeUs = frame.receiveTimeUs;
        }

        return nowUs > baseTimeUs &&
            nowUs - baseTimeUs > kReceiverSafetyExpireUs;
    }

    double UdpReceiver::CalculateFrameAgeMs(
        const CompletedFrame& frame,
        uint64_t nowUs
    ) const {
        uint64_t baseTimeUs = frame.sendTimeUs;

        if (baseTimeUs == 0 || nowUs < baseTimeUs) {
            baseTimeUs = frame.receiveTimeUs;
        }

        if (nowUs <= baseTimeUs) {
            return 0.0;
        }

        return static_cast<double>(nowUs - baseTimeUs) / 1000.0;
    }

    void UdpReceiver::UpdateJitterBufferAutoMode(uint64_t nowUs) {
        if (!jitterBufferAutoModeEnabled_.load()) {
            return;
        }

        constexpr uint64_t kAutoUpdateIntervalUs = 500000; // 0.5秒ごと
        constexpr uint32_t kMinAutoDelayMs = 5;
        constexpr uint32_t kMaxAutoDelayMs = 80;
        constexpr uint32_t kMaxStepUpMs = 5;
        constexpr uint32_t kMaxStepDownMs = 3;

        const uint64_t lastUpdateUs = lastJitterAutoUpdateUs_.load();

        if (lastUpdateUs != 0 &&
            nowUs > lastUpdateUs &&
            nowUs - lastUpdateUs < kAutoUpdateIntervalUs) {
            return;
        }

        lastJitterAutoUpdateUs_.store(nowUs);

        const NetworkStatsSnapshot snapshot = stats_.GetSnapshot();

        const double currentJitterMs = snapshot.currentJitterMs;
        const double averageJitterMs = snapshot.averageJitterMs;
        const double maxJitterMs = snapshot.maxJitterMs;

        // ============================================================
        // Auto Delay Calculation
        // ------------------------------------------------------------
        // averageJitterを基準にしつつ、
        // currentJitterが跳ねた場合とmaxJitterが大きい場合は余裕を持たせる。
        //
        // 狙い:
        // - 平常時は低遅延
        // - 揺れたときだけ少しバッファを増やす
        // - 急激な変化で表示リズムを壊さない
        // ============================================================
        double calculatedDelayMs = 5.0;

        calculatedDelayMs += averageJitterMs * 3.0;

        if (currentJitterMs > averageJitterMs * 2.0) {
            calculatedDelayMs += 5.0;
        }

        if (maxJitterMs >= 25.0) {
            calculatedDelayMs = (std::max)(
                calculatedDelayMs,
                averageJitterMs * 2.0 + 15.0
                );
        }

        uint32_t targetDelayMs = static_cast<uint32_t>(
            std::ceil(calculatedDelayMs)
            );

        targetDelayMs = (std::max)(targetDelayMs, kMinAutoDelayMs);
        targetDelayMs = (std::min)(targetDelayMs, kMaxAutoDelayMs);

        const uint32_t currentDelayMs = jitterBuffer_.GetTargetDelayMs();

        uint32_t smoothedDelayMs = currentDelayMs;

        if (targetDelayMs > currentDelayMs) {
            const uint32_t diff = targetDelayMs - currentDelayMs;
            smoothedDelayMs = currentDelayMs + (std::min)(diff, kMaxStepUpMs);
        }
        else if (targetDelayMs < currentDelayMs) {
            const uint32_t diff = currentDelayMs - targetDelayMs;
            smoothedDelayMs = currentDelayMs - (std::min)(diff, kMaxStepDownMs);
        }

        jitterBuffer_.SetTargetDelayMs(smoothedDelayMs);

        stats_.OnJitterBufferUpdated(
            jitterBuffer_.GetBufferedFrameCount(),
            jitterBuffer_.GetTargetDelayMs()
        );

        stats_.OnJitterBufferAutoModeUpdated(
            true,
            smoothedDelayMs
        );
    }

    void UdpReceiver::ReceiveLoop() {
        std::vector<uint8_t> buffer(kReceiveBufferSize);

        while (running_) {
            sockaddr_in fromAddr{};
            int fromLen = sizeof(fromAddr);

            bool ready=true;
            if(orderedDecodeQueue_) {
                fd_set readable;FD_ZERO(&readable);FD_SET(socket_,&readable);
                timeval timeout{0,10000};
                const int selected=select(0,&readable,nullptr,nullptr,&timeout);
                ready=selected>0;
                if(selected==0)WSASetLastError(WSAETIMEDOUT);
            }
            // Research uses readiness polling followed by a blocking receive,
            // avoiding cancellation of an in-flight datagram receive on timeout.
            int received = ready ? recvfrom(
                socket_,
                reinterpret_cast<char*>(buffer.data()),
                static_cast<int>(buffer.size()),
                0,
                reinterpret_cast<sockaddr*>(&fromAddr),
                &fromLen
            ) : -1;

            const uint64_t receiveTimeUs = NowMicroseconds(); // immediately after recvfrom
            if (!running_) {
                break;
            }

            if (received <= 0) {
                const int error = WSAGetLastError();
                if (error == WSAETIMEDOUT || error == WSAEWOULDBLOCK) {
                    const uint64_t nowUs = NowMicroseconds();
                    SendDeadlineNacks(nowUs);
                    if (hasLastRnvpDataAddr_) {
                        SendTransportFeedback(lastRnvpDataAddr_, false);
                    }
                    FlushPendingKeyFrameRequest(nowUs);
                }
                continue;
            }

            if (static_cast<size_t>(received) < sizeof(uint32_t)) {
                continue;
            }

            const uint32_t magic = ReadU32BE(buffer.data());

            // ========================================================
            // RNVP v1 packet
            // ========================================================
            if (magic == kRnvpMagic) {
                if(GetEnvironmentVariableA("TR2_REACH_PACKET_TRACE",nullptr,0)) {
                    RnvpHeaderV1 h{};
                    if(DecodeRnvpHeaderV1(buffer.data(),received,h))std::osyncstream(net::DiagnosticStderr())<<"packet_rx,"<<h.sequence<<','<<h.frameId<<','<<h.chunkIndex<<','<<received<<'\n';
                }
                HandleRnvpPacket(
                    buffer.data(),
                    static_cast<size_t>(received),
                    receiveTimeUs,
                    fromAddr
                );

                SendDeadlineNacks(receiveTimeUs);
                FlushPendingKeyFrameRequest(receiveTimeUs);
                continue;
            }

            // ========================================================
            // Legacy packet
            // ========================================================
            if (magic == kPacketMagic) {
                auto completed = reassembler_.PushPacket(
                    buffer.data(),
                    static_cast<size_t>(received),
                    receiveTimeUs
                );

                if (completed) {
                    PushCompletedFrameToJitterBuffer(
                        std::move(*completed),
                        receiveTimeUs
                    );
                }

                continue;
            }

            // Unknown packet
        }
    }

    void UdpReceiver::HandleRnvpPacket(
        const uint8_t* packetData,
        size_t packetSize,
        uint64_t receiveTimeUs,
        const sockaddr_in& fromAddr
    ) {
        RnvpHeaderV1 header;
        if (!DecodeRnvpHeaderV1(packetData, packetSize, header)) {
            return;
        }

        const PacketType packetType = static_cast<PacketType>(header.packetType);

        const uint8_t* payload = packetData + header.headerSize;
        const size_t payloadSize = header.payloadSize;

        switch (packetType) {
        case PacketType::Data:
        case PacketType::Fec: {
            lastRnvpDataAddr_ = fromAddr;
            hasLastRnvpDataAddr_ = true;
            TrackTransportFeedback(header, receiveTimeUs);

            FrameAckInfo ackInfo{};

            auto completed = reassembler_.PushPacketWithAckInfo(
                packetData,
                packetSize,
                receiveTimeUs,
                &ackInfo
            );
            if(arrivalObserver_)arrivalObserver_(ackInfo,receiveTimeUs);

            // ============================================================
            // ACK policy
            // ------------------------------------------------------------
            // 以前はData packetを1つ受け取るたびにACKを返していた。
            // それだとACK数が多すぎて逆方向の通信負荷が増える。
            //
            // まずは低遅延映像向けに、
            // 「LastChunkを受け取ったときだけACKを返す」方式にする。
            // ============================================================
            const bool isLastChunk =
                packetType == PacketType::Data &&
                (header.flags & PacketFlag_LastChunk) != 0;

            bool ackSentForPacket = false;
            if (ackInfo.valid && isLastChunk && SendRnvpAck(header, ackInfo, fromAddr)) {
                ackSentForPacket = true;

                if (ackInfo.missingChunkCount > 0) {
                    consecutiveIncompleteFrames_++;

                    const bool missingAckRequestsKeyFrame =
                        ackInfo.missingChunkCount >= 2 ||
                        consecutiveIncompleteFrames_ >= 2;

                    if (missingAckRequestsKeyFrame) {
                        const bool syncRisk =
                            ackInfo.codecType == CodecType::H264 &&
                            ackInfo.keyFrame;
                        RequestKeyFrameInternal(
                            ackInfo.frameId,
                            "missing-ack",
                            syncRisk,
                            receiveTimeUs,
                            fromAddr);
                    }
                }
            }

            if (completed) {
                consecutiveIncompleteFrames_ = 0;
                if (ackInfo.valid &&
                    ackInfo.missingChunkCount == 0 &&
                    !ackSentForPacket) {
                    SendRnvpAck(header, ackInfo, fromAddr);
                }

                PushCompletedFrameToJitterBuffer(
                    std::move(*completed),
                    receiveTimeUs
                );
            }

            SendTransportFeedback(fromAddr, false);

            break;
        }

        case PacketType::Ping:
            HandleRnvpPing(header, payload, payloadSize, fromAddr);
            break;

        case PacketType::Pong:
            HandleRnvpPong(header, payload, payloadSize);
            break;

        case PacketType::Ack:
            HandleRnvpAck(header, payload, payloadSize);
            break;

        case PacketType::Control:
            HandleRnvpControl(header, payload, payloadSize);
            break;

        default:
            break;
        }
    }

    void UdpReceiver::HandleRnvpPing(
        const RnvpHeaderV1& header,
        const uint8_t* payload,
        size_t payloadSize,
        const sockaddr_in& fromAddr
    ) {
        PingPayload ping{};
        if (!DecodePingPayload(payload, payloadSize, ping)) {
            return;
        }

        SendRnvpPong(header, ping, fromAddr);
    }

    void UdpReceiver::HandleRnvpPong(
        const RnvpHeaderV1& header,
        const uint8_t* payload,
        size_t payloadSize
    ) {
        (void)header;

        PongPayload pong{};
        if (!DecodePongPayload(payload, payloadSize, pong)) {
            return;
        }

        const uint64_t nowUs = NowMicroseconds();

        if (nowUs >= pong.clientTimeUs) {
            const double rttMs =
                static_cast<double>(nowUs - pong.clientTimeUs) / 1000.0;

            net::DiagnosticStdout() << "[RNVP] Pong received. RTT = "
                << rttMs << " ms\n";
        }
    }

    void UdpReceiver::HandleRnvpAck(
        const RnvpHeaderV1& header,
        const uint8_t* payload,
        size_t payloadSize
    ) {
        (void)header;

        AckPayload ack{};
        if (!DecodeAckPayload(payload, payloadSize, ack)) {
            return;
        }

        net::DiagnosticStdout() << "[RNVP] Ack received. frameId="
            << ack.frameId
            << " receivedChunks="
            << ack.receivedChunkCount
            << " missingChunks="
            << ack.missingChunkCount
            << " missingList="
            << ack.missingChunkIndices.size()
            << " latestSequence="
            << ack.latestSequence
            << "\n";
    }

    void UdpReceiver::HandleRnvpControl(
        const RnvpHeaderV1& header,
        const uint8_t* payload,
        size_t payloadSize
    ) {
        (void)header;

        ControlPayload control{};
        if (!DecodeControlPayload(payload, payloadSize, control)) {
            return;
        }

        const ControlCommand command =
            static_cast<ControlCommand>(control.command);

        switch (command) {
        case ControlCommand::SetJpegQuality:
            net::DiagnosticStdout() << "[RNVP] Control: SetJpegQuality = "
                << control.value << "\n";
            break;

        case ControlCommand::SetTargetFps:
            net::DiagnosticStdout() << "[RNVP] Control: SetTargetFps = "
                << control.value << "\n";
            break;

        case ControlCommand::SetBitrateKbps:
            net::DiagnosticStdout() << "[RNVP] Control: SetBitrateKbps = "
                << control.value << "\n";
            break;

        case ControlCommand::RequestKeyFrame:
            net::DiagnosticStdout() << "[RNVP] Control: RequestKeyFrame\n";
            break;

        case ControlCommand::ResetStats:
            net::DiagnosticStdout() << "[RNVP] Control: ResetStats\n";
            ResetStats();
            break;

        default:
            net::DiagnosticStdout() << "[RNVP] Control: Unknown command = "
                << static_cast<int>(control.command)
                << " value="
                << control.value
                << "\n";
            break;
        }
    }

    void UdpReceiver::SendRnvpPong(
        const RnvpHeaderV1& pingHeader,
        const PingPayload& pingPayload,
        const sockaddr_in& toAddr
    ) {
        if (socket_ == INVALID_SOCKET) {
            return;
        }

        PongPayload pong{};
        pong.clientTimeUs = pingPayload.clientTimeUs;
        pong.serverTimeUs = NowMicroseconds();

        constexpr size_t payloadSize = 16;

        std::vector<uint8_t> packet(kRnvpHeaderV1Size + payloadSize);

        RnvpHeaderV1 header{};
        header.magic = kRnvpMagic;
        header.version = kRnvpVersion;
        header.packetType = static_cast<uint8_t>(PacketType::Pong);
        header.headerSize = static_cast<uint16_t>(kRnvpHeaderV1Size);

        header.sequence = NextRNVPSequence();
        header.streamId = pingHeader.streamId;

        header.frameId = 0;
        header.chunkIndex = 0;
        header.chunkCount = 0;

        header.sendTimeUs = NowMicroseconds();
        header.payloadSize = static_cast<uint32_t>(payloadSize);
        header.flags = PacketFlag_None;
        header.codecType = static_cast<uint8_t>(CodecType::Unknown);

        EncodeRnvpHeaderV1(packet.data(), header);
        EncodePongPayload(packet.data() + kRnvpHeaderV1Size, pong);

        const int sent = sendHook_?sendHook_(socket_,std::span<const uint8_t>(packet.data(),packet.size()),toAddr):sendto(
            socket_,
            reinterpret_cast<const char*>(packet.data()),
            static_cast<int>(packet.size()),
            0,
            reinterpret_cast<const sockaddr*>(&toAddr),
            sizeof(toAddr)
        );

        if (sent == SOCKET_ERROR) {
            net::DiagnosticStderr() << "[UdpReceiver] SendRnvpPong failed: "
                << WSAGetLastError() << "\n";
        }
    }

    bool UdpReceiver::SendRnvpAck(
        const RnvpHeaderV1& dataHeader,
        const FrameAckInfo& candidate,
        const sockaddr_in& toAddr
    ) {
        if (socket_ == INVALID_SOCKET) {
            return false;
        }

        FrameAckInfo ackInfo=candidate;
        if(!reassembler_.ApproveMissingAck(ackInfo,NowMicroseconds(),kFrameNackMinRecoverySlackUs))return false;

        AckPayload ack{};
        ack.frameId = ackInfo.frameId;
        ack.receivedChunkCount = ackInfo.receivedChunkCount;
        ack.missingChunkCount = ackInfo.missingChunkCount;
        ack.latestSequence = ackInfo.latestSequence;
        ack.missingChunkIndices = ackInfo.missingChunkIndices;

        const size_t payloadSize = CalculateAckPayloadSize(ack);

        std::vector<uint8_t> packet(kRnvpHeaderV1Size + payloadSize);

        RnvpHeaderV1 header{};
        header.magic = kRnvpMagic;
        header.version = kRnvpVersion;
        header.packetType = static_cast<uint8_t>(PacketType::Ack);
        header.headerSize = static_cast<uint16_t>(kRnvpHeaderV1Size);

        header.sequence = NextRNVPSequence();
        header.streamId = dataHeader.streamId;

        header.frameId = ackInfo.frameId;
        header.chunkIndex = 0;
        header.chunkCount = 0;

        header.sendTimeUs = NowMicroseconds();
        header.payloadSize = static_cast<uint32_t>(payloadSize);
        header.flags = ackInfo.keyFrame
            ? PacketFlag_KeyFrame
            : PacketFlag_None;
        header.codecType = static_cast<uint8_t>(ackInfo.codecType);

        EncodeRnvpHeaderV1(packet.data(), header);
        EncodeAckPayload(packet.data() + kRnvpHeaderV1Size, ack);

        const uint64_t deadline=ackInfo.missingChunkCount&&ackInfo.recoveryDeadlineUs>kFrameNackMinRecoverySlackUs?
            ackInfo.recoveryDeadlineUs-kFrameNackMinRecoverySlackUs:0;
        const int sent = deadline&&deadlineSendHook_?deadlineSendHook_(socket_,packet,toAddr,deadline):
            sendHook_?sendHook_(socket_,std::span<const uint8_t>(packet.data(),packet.size()),toAddr):sendto(
            socket_,
            reinterpret_cast<const char*>(packet.data()),
            static_cast<int>(packet.size()),
            0,
            reinterpret_cast<const sockaddr*>(&toAddr),
            sizeof(toAddr)
        );

        if (sent == SOCKET_ERROR) {
            net::DiagnosticStderr() << "[UdpReceiver] SendRnvpAck failed: "
                << WSAGetLastError() << "\n";
        }
        return sent==static_cast<int>(packet.size()); // zero/-2 are pre-send rejection, not success
    }

    uint64_t UdpReceiver::CalculateDynamicNackDeadlineUs(
        uint64_t nowUs,
        uint64_t baseDeadlineUs
    ) {
        if (!DynamicNackDeadlineEnabled()) {
            dynamicNackDeadlineUs_ = baseDeadlineUs;
            stats_.OnDynamicNackDeadlineUpdated(
                dynamicNackDeadlineUs_,
                0.0,
                0.0,
                0.0,
                "fixed-disabled");
            return dynamicNackDeadlineUs_;
        }

        constexpr uint64_t kUpdateIntervalUs = 250000;
        constexpr uint64_t kStepUs = 5000;
        constexpr uint64_t kRecoverStepUs = 1000;
        constexpr uint64_t kMinDeadlineUs = 15000;
        constexpr uint64_t kMaxDeadlineUs = 45000;

        if (dynamicNackDeadlineUs_ == 0) {
            dynamicNackDeadlineUs_ = baseDeadlineUs;
        }

        const uint64_t recoveryExpireUs = NackRecoveryExpireUs();
        const uint64_t maxDeadlineWithSlack =
            recoveryExpireUs > kFrameNackMinRecoverySlackUs + kRecoverStepUs
            ? recoveryExpireUs - kFrameNackMinRecoverySlackUs - kRecoverStepUs
            : baseDeadlineUs;
        const uint64_t maxAllowedDeadlineUs =
            (std::min)(kMaxDeadlineUs, maxDeadlineWithSlack);
        const uint64_t minAllowedDeadlineUs =
            (std::min)(kMinDeadlineUs, maxAllowedDeadlineUs);

        dynamicNackDeadlineUs_ = std::clamp(
            dynamicNackDeadlineUs_,
            minAllowedDeadlineUs,
            maxAllowedDeadlineUs);

        if (lastDynamicNackUpdateUs_ != 0 &&
            nowUs >= lastDynamicNackUpdateUs_ &&
            nowUs - lastDynamicNackUpdateUs_ < kUpdateIntervalUs) {
            return dynamicNackDeadlineUs_;
        }

        const NetworkStatsSnapshot snapshot = stats_.GetSnapshot();
        const auto subtractCounter = [](uint64_t current, uint64_t previous) {
            return current >= previous ? current - previous : uint64_t{ 0 };
        };

        const uint64_t usefulDelta = subtractCounter(
            snapshot.retransmitUsefulChunks,
            lastRetransmitUsefulChunks_);
        const uint64_t duplicateDelta = subtractCounter(
            snapshot.retransmitDuplicatePackets,
            lastRetransmitDuplicatePackets_);
        const uint64_t lateAfterCompletedDelta = subtractCounter(
            snapshot.retransmitLateAfterCompletedPackets,
            lastRetransmitLateAfterCompletedPackets_);
        const uint64_t lateAfterExpiredDelta = subtractCounter(
            snapshot.retransmitLateAfterExpiredPackets,
            lastRetransmitLateAfterExpiredPackets_);
        const uint64_t completedDelta = subtractCounter(
            snapshot.retransmitCompletedFrames,
            lastRetransmitCompletedFrames_);
        const uint64_t expiredDelta = subtractCounter(
            snapshot.retransmitExpiredFrames,
            lastRetransmitExpiredFrames_);

        lastRetransmitUsefulChunks_ = snapshot.retransmitUsefulChunks;
        lastRetransmitDuplicatePackets_ = snapshot.retransmitDuplicatePackets;
        lastRetransmitLateAfterCompletedPackets_ =
            snapshot.retransmitLateAfterCompletedPackets;
        lastRetransmitLateAfterExpiredPackets_ =
            snapshot.retransmitLateAfterExpiredPackets;
        lastRetransmitCompletedFrames_ = snapshot.retransmitCompletedFrames;
        lastRetransmitExpiredFrames_ = snapshot.retransmitExpiredFrames;
        lastDynamicNackUpdateUs_ = nowUs;

        const uint64_t duplicatePressureDelta =
            duplicateDelta + lateAfterCompletedDelta;
        const uint64_t expiredPressureDelta =
            expiredDelta + lateAfterExpiredDelta;
        const uint64_t arrivalDelta =
            usefulDelta + duplicatePressureDelta + lateAfterExpiredDelta;
        const uint64_t outcomeDelta =
            completedDelta + expiredPressureDelta;
        const double usefulnessRatio =
            arrivalDelta > 0
            ? static_cast<double>(usefulDelta) /
                static_cast<double>(arrivalDelta)
            : 0.0;
        const double duplicateRatio =
            arrivalDelta > 0
            ? static_cast<double>(duplicatePressureDelta) /
                static_cast<double>(arrivalDelta)
            : 0.0;
        const double expiredAfterRetransmitRatio =
            outcomeDelta > 0
            ? static_cast<double>(expiredPressureDelta) /
                static_cast<double>(outcomeDelta)
            : 0.0;

        const char* reason = "stable";
        if (arrivalDelta < 4 && outcomeDelta < 2) {
            reason = "insufficient-sample";
            if (dynamicNackDeadlineUs_ > baseDeadlineUs) {
                dynamicNackDeadlineUs_ =
                    (std::max)(baseDeadlineUs,
                        dynamicNackDeadlineUs_ - kRecoverStepUs);
            }
            else if (dynamicNackDeadlineUs_ < baseDeadlineUs) {
                dynamicNackDeadlineUs_ =
                    (std::min)(baseDeadlineUs,
                        dynamicNackDeadlineUs_ + kRecoverStepUs);
            }
        }
        else if (expiredPressureDelta > 0 &&
            expiredAfterRetransmitRatio >= 0.25) {
            reason = "retransmit-late";
            dynamicNackDeadlineUs_ =
                dynamicNackDeadlineUs_ > minAllowedDeadlineUs + kStepUs
                ? dynamicNackDeadlineUs_ - kStepUs
                : minAllowedDeadlineUs;
        }
        else if (duplicatePressureDelta >= 3 && duplicateRatio >= 0.18) {
            reason = "duplicate-guard";
            dynamicNackDeadlineUs_ =
                (std::min)(maxAllowedDeadlineUs,
                    dynamicNackDeadlineUs_ + kStepUs);
        }
        else if (usefulnessRatio >= 0.80 &&
            duplicateRatio <= 0.12 &&
            expiredDelta == 0) {
            reason = "useful-stable";
            if (dynamicNackDeadlineUs_ > baseDeadlineUs) {
                dynamicNackDeadlineUs_ =
                    (std::max)(baseDeadlineUs,
                        dynamicNackDeadlineUs_ - kRecoverStepUs);
            }
            else if (dynamicNackDeadlineUs_ < baseDeadlineUs) {
                dynamicNackDeadlineUs_ =
                    (std::min)(baseDeadlineUs,
                        dynamicNackDeadlineUs_ + kRecoverStepUs);
            }
        }

        dynamicNackDeadlineUs_ = std::clamp(
            dynamicNackDeadlineUs_,
            minAllowedDeadlineUs,
            maxAllowedDeadlineUs);

        stats_.OnDynamicNackDeadlineUpdated(
            dynamicNackDeadlineUs_,
            usefulnessRatio,
            duplicateRatio,
            expiredAfterRetransmitRatio,
            reason);

        return dynamicNackDeadlineUs_;
    }

    void UdpReceiver::SendDeadlineNacks(uint64_t nowUs) {
        if (!hasLastRnvpDataAddr_) {
            return;
        }

        const uint64_t recoveryExpireUs = NackRecoveryExpireUs();
        const uint64_t nackDeadlineUs =
            CalculateDynamicNackDeadlineUs(
                nowUs,
                NackInitialDeadlineUs(kFrameNackDeadlineUs));

        FrameRecoveryActions recoveryActions =
            reassembler_.CollectRecoveryActions(
                nowUs,
                nackDeadlineUs,
                kFrameNackIntervalUs,
                recoveryExpireUs,
                kFrameNackMinRecoverySlackUs,
                kMaxDeadlineNacksPerFrame
            );

        if (recoveryActions.expiredFrameCount > 0) {
            consecutiveIncompleteFrames_ +=
                recoveryActions.expiredFrameCount;

            const bool expiredRequestsKeyFrame =
                recoveryActions.expiredAfterNackCount > 0 ||
                recoveryActions.expiredFrameCount >= 2 ||
                consecutiveIncompleteFrames_ >= 3;

            if (expiredRequestsKeyFrame) {
                const bool syncRisk =
                    recoveryActions.lastExpiredCodecType == CodecType::H264 &&
                    recoveryActions.lastExpiredKeyFrame;
                RequestKeyFrameInternal(
                    recoveryActions.lastExpiredFrameId,
                    "deadline-expired",
                    syncRisk,
                    nowUs,
                    lastRnvpDataAddr_);
            }
        }

        for (const FrameAckInfo& candidateAckInfo : recoveryActions.nackAckInfos) {
            FrameAckInfo ackInfo{};
            if (!reassembler_.RefreshNackAckInfo(
                    candidateAckInfo,
                    NowMicroseconds(),
                    kFrameNackMinRecoverySlackUs,
                    ackInfo)) {
                continue;
            }

            RnvpHeaderV1 syntheticHeader{};
            syntheticHeader.streamId = ackInfo.streamId;
            syntheticHeader.frameId = ackInfo.frameId;

            if(!SendRnvpAck(
                syntheticHeader,
                ackInfo,
                lastRnvpDataAddr_
            ))continue;

            stats_.OnDeadlineNackSent(
                ackInfo.missingChunkCount,
                ackInfo.codecType,
                ackInfo.keyFrame,
                ackInfo.largeFrame);

            consecutiveIncompleteFrames_++;

            const bool nackRequestsKeyFrame =
                ackInfo.missingChunkCount >= 2 ||
                consecutiveIncompleteFrames_ >= 3;

            if (nackRequestsKeyFrame) {
                const bool syncRisk =
                    ackInfo.codecType == CodecType::H264 &&
                    ackInfo.keyFrame;
                RequestKeyFrameInternal(
                    ackInfo.frameId,
                    "deadline-nack-missing",
                    syncRisk,
                    nowUs,
                    lastRnvpDataAddr_);
            }
        }
    }

    void UdpReceiver::TrackTransportFeedback(
        const RnvpHeaderV1& dataHeader,
        uint64_t receiveTimeUs
    ) {
        if(transportFeedbackStream_!=dataHeader.streamId){
            pendingTransportFeedback_.clear();hasLastTransportFeedbackSequence_=false;
            transportFeedbackStream_=dataHeader.streamId;
        }
        if (!hasLastTransportFeedbackSequence_) {
            hasLastTransportFeedbackSequence_ = true;
            lastTransportFeedbackSequence_ = dataHeader.sequence;
        }
        else {
            const uint32_t expectedNext = lastTransportFeedbackSequence_ + 1;
            if (dataHeader.sequence > expectedNext) {
                for (uint32_t missingSequence = expectedNext;
                    missingSequence < dataHeader.sequence;
                    ++missingSequence) {
                    if (pendingTransportFeedback_.size() >=
                        kMaxTransportFeedbackEntries) {
                        break;
                    }

                    PendingTransportFeedback missing{};
                    missing.sequence = missingSequence;
                    missing.received = false;
                    pendingTransportFeedback_.push_back(missing);
                }
            }

            if (dataHeader.sequence > lastTransportFeedbackSequence_) {
                lastTransportFeedbackSequence_ = dataHeader.sequence;
            }
        }

        PendingTransportFeedback received{};
        received.sequence = dataHeader.sequence;
        received.received = true;
        received.receiveTimeUs = receiveTimeUs;
        pendingTransportFeedback_.push_back(received);

        while (pendingTransportFeedback_.size() >
            kMaxTransportFeedbackEntries) {
            pendingTransportFeedback_.pop_front();
        }
    }

    void UdpReceiver::SendTransportFeedback(
        const sockaddr_in& toAddr,
        bool force
    ) {
        if (socket_ == INVALID_SOCKET ||
            pendingTransportFeedback_.empty()) {
            return;
        }

        const uint64_t nowUs = NowMicroseconds();
        const bool intervalElapsed =
            lastTransportFeedbackSendUs_ == 0 ||
            nowUs > lastTransportFeedbackSendUs_ + kTransportFeedbackIntervalUs;
        if (!force &&
            pendingTransportFeedback_.size() < kTransportFeedbackBatchSize &&
            !intervalElapsed) {
            return;
        }

        const auto [baseSequence,entryCount] = FeedbackSequenceWindow(pendingTransportFeedback_,kMaxTransportFeedbackEntries);
        if (entryCount == 0) {
            return;
        }

        uint64_t referenceReceiveTimeUs = 0;
        for (size_t i = 0; i < entryCount; ++i) {
            const PendingTransportFeedback& pending =
                pendingTransportFeedback_[i];
            if (pending.received) {
                referenceReceiveTimeUs = pending.receiveTimeUs;
                break;
            }
        }
        if (referenceReceiveTimeUs == 0) {
            referenceReceiveTimeUs = nowUs;
        }

        TransportFeedbackPayload feedback{};
        feedback.baseSequence = baseSequence;
        feedback.feedbackSequence = transportFeedbackSequence_++;
        feedback.referenceReceiveTimeUs = referenceReceiveTimeUs;
        feedback.entries.reserve(entryCount);

        for (size_t i = 0; i < entryCount; ++i) {
            const PendingTransportFeedback& pending =
                pendingTransportFeedback_.front();

            TransportFeedbackEntry entry{};
            entry.sequenceDelta = static_cast<uint16_t>(pending.sequence-baseSequence);

            if (pending.received) {
                entry.flags = TransportFeedbackFlag_Received;
                entry.receiveDeltaUs = pending.receiveTimeUs >=
                    referenceReceiveTimeUs
                    ? static_cast<uint32_t>(
                        (std::min)(
                            pending.receiveTimeUs - referenceReceiveTimeUs,
                            static_cast<uint64_t>(
                                (std::numeric_limits<uint32_t>::max)())
                        ))
                    : 0;
            }
            else {
                entry.flags = TransportFeedbackFlag_Missing;
                entry.receiveDeltaUs = 0;
            }

            feedback.entries.push_back(entry);
            pendingTransportFeedback_.pop_front();
        }

        feedback.packetStatusCount =
            static_cast<uint16_t>(feedback.entries.size());

        const size_t payloadSize =
            CalculateTransportFeedbackPayloadSize(feedback);
        std::vector<uint8_t> packet(kRnvpHeaderV1Size + payloadSize);

        RnvpHeaderV1 header{};
        header.magic = kRnvpMagic;
        header.version = kRnvpVersion;
        header.packetType =
            static_cast<uint8_t>(PacketType::TransportFeedback);
        header.headerSize = static_cast<uint16_t>(kRnvpHeaderV1Size);
        header.sequence = NextRNVPSequence();
        header.streamId = transportFeedbackStream_;
        header.frameId = 0;
        header.chunkIndex = 0;
        header.chunkCount = 0;
        header.sendTimeUs = nowUs;
        header.payloadSize = static_cast<uint32_t>(payloadSize);
        header.flags = PacketFlag_Control;
        header.codecType = static_cast<uint8_t>(CodecType::Unknown);

        EncodeRnvpHeaderV1(packet.data(), header);
        EncodeTransportFeedbackPayload(
            packet.data() + kRnvpHeaderV1Size,
            feedback
        );

        const int sent = sendHook_?sendHook_(socket_,std::span<const uint8_t>(packet.data(),packet.size()),toAddr):sendto(
            socket_,
            reinterpret_cast<const char*>(packet.data()),
            static_cast<int>(packet.size()),
            0,
            reinterpret_cast<const sockaddr*>(&toAddr),
            sizeof(toAddr)
        );

        if (sent == SOCKET_ERROR) {
            net::DiagnosticStderr() << "[UdpReceiver] SendTransportFeedback failed: "
                << WSAGetLastError() << "\n";
            return;
        }

        lastTransportFeedbackSendUs_ = nowUs;
    }

    void UdpReceiver::SendRnvpControl(
        const RnvpHeaderV1& dataHeader,
        ControlCommand command,
        uint32_t value,
        const sockaddr_in& toAddr
    ) {
        if (socket_ == INVALID_SOCKET) {
            return;
        }

        ControlPayload control{};
        control.command = static_cast<uint8_t>(command);
        control.value = value;

        constexpr size_t payloadSize = 8;

        std::vector<uint8_t> packet(kRnvpHeaderV1Size + payloadSize);

        RnvpHeaderV1 header{};
        header.magic = kRnvpMagic;
        header.version = kRnvpVersion;
        header.packetType = static_cast<uint8_t>(PacketType::Control);
        header.headerSize = static_cast<uint16_t>(kRnvpHeaderV1Size);

        header.sequence = NextRNVPSequence();
        header.streamId = dataHeader.streamId;

        header.frameId = dataHeader.frameId;
        header.chunkIndex = 0;
        header.chunkCount = 0;

        header.sendTimeUs = NowMicroseconds();
        header.payloadSize = static_cast<uint32_t>(payloadSize);
        header.flags = PacketFlag_Control;
        header.codecType = static_cast<uint8_t>(CodecType::Unknown);

        EncodeRnvpHeaderV1(packet.data(), header);
        EncodeControlPayload(packet.data() + kRnvpHeaderV1Size, control);

        const int sent = sendHook_?sendHook_(socket_,std::span<const uint8_t>(packet.data(),packet.size()),toAddr):sendto(
            socket_,
            reinterpret_cast<const char*>(packet.data()),
            static_cast<int>(packet.size()),
            0,
            reinterpret_cast<const sockaddr*>(&toAddr),
            sizeof(toAddr)
        );

        if (sent == SOCKET_ERROR) {
            net::DiagnosticStderr() << "[UdpReceiver] SendRnvpControl failed: "
                << WSAGetLastError() << "\n";
            return;
        }

        if (command == ControlCommand::RequestKeyFrame) {
            net::DiagnosticStdout() << "[UdpReceiver] RequestKeyFrame sent. frameId="
                << value << "\n";
        }
    }

    uint64_t UdpReceiver::NowMicroseconds() const {
        using namespace std::chrono;

        return static_cast<uint64_t>(
            duration_cast<microseconds>(
                steady_clock::now().time_since_epoch()
            ).count()
            );
    }

    uint32_t UdpReceiver::NextRNVPSequence() {
        return rnvpSequence_.fetch_add(1, std::memory_order_relaxed);
    }

} // namespace net

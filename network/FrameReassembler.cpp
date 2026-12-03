#include "FrameReassembler.h"

#include <Windows.h>

#include <algorithm>
#include <chrono>
#include <stdexcept>
#include <cstring>
#include <sstream>
#include <utility>

namespace net {
    namespace {
        constexpr uint16_t kH264LargeAuChunkThreshold = 8;
        constexpr uint64_t kH264DeltaRecoveryExpireUs = 140000;
        constexpr uint64_t kH264LargeRecoveryExtraUs = 30000;
        constexpr uint64_t kH264KeyRecoveryExtraUs = 45000;
        constexpr uint64_t kH264KeyNackDeadlineUs = 22000;
        constexpr uint64_t kH264KeyNackIntervalUs = 18000;
        constexpr uint64_t kH264KeyTinyMissingNackDeadlineUs = 12000;
        constexpr uint64_t kH264KeyTinyMissingNackIntervalUs = 9000;
        constexpr uint64_t kH264KeyTinyEarlyMissingNackDeadlineUs = 6000;
        constexpr uint64_t kH264KeyTinyEarlyMissingNackIntervalUs = 6000;
        constexpr uint32_t kH264KeyExtraNacks = 0;
        constexpr uint32_t kH264KeySmallMissingChunkThreshold = 4;
        constexpr uint32_t kH264KeyTinyMissingChunkThreshold = 2;
        constexpr uint64_t kH264KeyTinyLastChanceMinSlackUs = 8000;
        constexpr uint64_t kH264KeyTinyLastChanceMaxSlackUs = 12000;
        constexpr uint32_t kH264KeySmallMissingMaxDeadlineRescues = 1;
        constexpr uint64_t kH264KeySmallMissingDeadlineRescueUs = 22000;
        constexpr uint64_t kH264KeyTinyMissingDeadlineRescueUs = 30000;
        constexpr uint64_t kH264KeySmallMissingLateRescueWindowUs = 15000;
        constexpr uint64_t kNackFecGraceUs = 5000;
        constexpr uint64_t kNackLikelyArrivalGraceUs = 4000;
        constexpr uint64_t kRecentArrivalWindowUs = 7000;
        constexpr uint64_t kRepairChunkBudgetUs = 2500;
        constexpr uint64_t kTooLateDecisionWindowUs = 45000;

        bool IsTruthyEnvValue(const char* value) {
            if (value == nullptr || value[0] == '\0') {
                return true;
            }
            return _stricmp(value, "0") != 0 &&
                _stricmp(value, "false") != 0 &&
                _stricmp(value, "off") != 0 &&
                _stricmp(value, "no") != 0;
        }

        bool H264KeyTinyLastChanceEnabled() {
            static const bool enabled = [] {
                char value[32]{};
                const DWORD length = GetEnvironmentVariableA(
                    "RNVP_H264_KEY_TINY_LAST_CHANCE",
                    value,
                    static_cast<DWORD>(sizeof(value))
                );
                if (length == 0 || length >= sizeof(value)) {
                    return false;
                }
                return IsTruthyEnvValue(value);
            }();
            return enabled;
        }

        bool H264KeyTinyEarlyNackEnabled() {
            static const bool enabled = [] {
                char value[32]{};
                const DWORD length = GetEnvironmentVariableA(
                    "RNVP_H264_KEY_TINY_EARLY_NACK",
                    value,
                    static_cast<DWORD>(sizeof(value))
                );
                if (length == 0 || length >= sizeof(value)) {
                    return true;
                }
                return IsTruthyEnvValue(value);
            }();
            return enabled;
        }
    }

    FrameReassembler::FrameReassembler(NetworkStats* stats)
        : stats_(stats) {
    }

    uint64_t FrameReassembler::CommonNow() const {
        if(commonClock_)return commonClock_();
        return std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
    }
    void FrameReassembler::SetComparisonCommon(bool enabled,CommonObserver observer,std::function<uint64_t()> clock) {
        std::lock_guard lock(mutex_);
        if(!pendingFrames_.empty())throw std::logic_error("comparison contract requires empty reassembler");
        comparisonCommon_=enabled;commonObserver_=std::move(observer);commonClock_=std::move(clock);
        if(enabled)h264CaptureRecoveryWindowUs_=190000;
        commonReserved_=commonPeak_=0;commonTombstones_.clear();commonBlockedUntil_=0;
    }
    void FrameReassembler::CommonSnapshot(CommonEvent& e) const {
        e.frames=pendingFrames_.size();e.reservedBytes=commonReserved_;e.peakReservedBytes=commonPeak_;
        e.tombstones=commonTombstones_.size();
        for(const auto& [key,f]:pendingFrames_){
            e.metadataBytes+=sizeof(PendingFrame)+f.chunks.capacity()*sizeof(std::vector<uint8_t>)+
                f.received.capacity()/8+f.fecParityGroups.capacity()*sizeof(FecParityGroup);
            for(const auto& c:f.chunks){e.payloadBytes+=c.size();e.payloadCapacity+=c.capacity();}
            for(const auto& g:f.fecParityGroups){e.payloadBytes+=g.parity.size();e.payloadCapacity+=g.parity.capacity();}
        }
    }
    void FrameReassembler::CommonRemember(uint64_t key,uint64_t now) {
        // Never evict a live tombstone. Saturation fails closed for new frames.
        for(auto it=commonTombstones_.begin();it!=commonTombstones_.end();)
            if(now>=it->second)it=commonTombstones_.erase(it);else ++it;
        const auto until=now+190000;
        if(commonTombstones_.size()<4096||commonTombstones_.count(key))commonTombstones_[key]=until;
        else commonBlockedUntil_=(std::max)(commonBlockedUntil_,until);
    }
    void FrameReassembler::CommonRelease(const PendingFrame& f,const char* reason,uint64_t now) {
        if(!comparisonCommon_||!f.reservation)return;
        commonReserved_-=f.reservation;
        if(commonObserver_){CommonEvent e;e.event="release";e.outcome=reason;e.eventUs=now;
            e.streamId=f.streamId;e.frameId=f.frameId;e.deadlineUs=f.recoveryExpireTimeUs;
            CommonSnapshot(e);commonObserver_(e);}
    }
    bool FrameReassembler::CommonExpired(PendingFrame& f,uint64_t now) {
        if(!comparisonCommon_)return false;
        UpdateCaptureDeadline(f);
        return now>=f.recoveryExpireTimeUs;
    }

    void FrameReassembler::SetStats(NetworkStats* stats) {
        std::lock_guard<std::mutex> lock(mutex_);
        stats_ = stats;
    }

    std::optional<CompletedFrame> FrameReassembler::PushPacket(
        const uint8_t* packetData,
        size_t packetSize,
        uint64_t receiveTimeUs
    ) {
        return PushPacketWithAckInfo(
            packetData,
            packetSize,
            receiveTimeUs,
            nullptr
        );
    }

    std::optional<CompletedFrame> FrameReassembler::PushPacketWithAckInfo(
        const uint8_t* packetData,
        size_t packetSize,
        uint64_t receiveTimeUs,
        FrameAckInfo* outAckInfo
    ) {
        if (outAckInfo) {
            *outAckInfo = FrameAckInfo{};
        }

        ParsedDataPacket parsed{};
        if (!TryParseDataPacket(packetData, packetSize, parsed)) {
            std::lock_guard lock(mutex_);
            if(comparisonCommon_&&commonObserver_){CommonEvent e;e.outcome="parse_rejected";
                e.packetBytes=packetSize;e.recvReturnUs=receiveTimeUs;e.applyBeginUs=e.eventUs=CommonNow();
                CommonSnapshot(e);commonObserver_(e);}
            return std::nullopt;
        }

        if (stats_) {
            stats_->OnPacketReceived(static_cast<uint32_t>(packetSize));
        }

        std::lock_guard<std::mutex> lock(mutex_);

        const uint64_t recvReturnUs=receiveTimeUs;
        if(comparisonCommon_)receiveTimeUs=CommonNow(); // sample AFTER acquiring the frame lock
        CommonEvent audit;audit.streamId=parsed.streamId;audit.frameId=parsed.frameId;
        audit.sequence=parsed.sequence;audit.flags=parsed.flags;audit.chunkIndex=parsed.chunkIndex;audit.chunkCount=parsed.chunkCount;
        audit.fec=parsed.isFec;audit.packetBytes=packetSize;audit.recvReturnUs=recvReturnUs;
        audit.applyBeginUs=receiveTimeUs;
        struct AuditExit {std::function<void()> done;~AuditExit(){done();}} auditExit{[&]{
            if(comparisonCommon_&&commonObserver_){audit.eventUs=CommonNow();CommonSnapshot(audit);commonObserver_(audit);}
        }};
        TrackRnvpSequence(parsed);
        CleanupOldFrames(receiveTimeUs);

        const uint64_t frameKey = MakeFrameKey(parsed.streamId, parsed.frameId);
        if(comparisonCommon_){
            for(auto it=commonTombstones_.begin();it!=commonTombstones_.end();)
                if(receiveTimeUs>=it->second)it=commonTombstones_.erase(it);else ++it;
            if(commonTombstones_.count(frameKey)&&!FindRetiredFrame(frameKey)){audit.outcome="terminal_history";return std::nullopt;}
            // Admission validation precedes vector allocation. This contract is H264/RNVP only.
            const bool invalid=!parsed.isRnvp||parsed.codecType!=CodecType::H264||
                !parsed.chunkCount||parsed.chunkCount>656||parsed.chunkIndex>=parsed.chunkCount||
                parsed.payloadSize>1200||parsed.sendTimeUs>recvReturnUs;
            if(invalid){
                audit.outcome="invalid_contract_packet";
                const auto old=pendingFrames_.find(frameKey);
                if(old!=pendingFrames_.end()){
                    RetireFrame(frameKey,old->second,RetiredFrameOutcome::Rejected,receiveTimeUs);
                    pendingFrames_.erase(old);
                }else CommonRemember(frameKey,receiveTimeUs);
                return std::nullopt;
            }
            if(!pendingFrames_.count(frameKey)){
                uint64_t base=parsed.sendTimeUs?parsed.sendTimeUs:recvReturnUs;
                if(!parsed.isFec&&parsed.chunkIndex==0&&parsed.payloadSize>=kH264AccessUnitPayloadHeaderV3Size){
                    const auto capture=ReadU64BE(parsed.payload+40);
                    if(ReadU32BE(parsed.payload)==kH264AccessUnitPayloadMagicV3&&ReadU32BE(parsed.payload+4)==parsed.frameId&&capture&&capture<=base){base=capture;audit.captureKnown=true;}
                }
                audit.deadlineUs=base+190000;
                if(receiveTimeUs>=audit.deadlineUs){audit.outcome="admission_deadline";CommonRemember(frameKey,receiveTimeUs);return std::nullopt;}
                const size_t charge=2ull*parsed.chunkCount*1200;
                const char* rejection=receiveTimeUs<commonBlockedUntil_?"history_capacity":
                    pendingFrames_.size()>=16?"frame_capacity":commonReserved_+charge>8388608?"byte_capacity":nullptr;
                if(rejection){audit.outcome=rejection;CommonRemember(frameKey,receiveTimeUs);return std::nullopt;}
            }
        }

        if (const RetiredFrameRecord* retired =
                FindRetiredFrame(frameKey)) {
            audit.outcome="retired";
            if (parsed.isRetransmit) {
                EmitRetiredFrameRetransmitOutcome(
                    *retired,
                    parsed,
                    receiveTimeUs);
            }
            if (stats_ && !parsed.isFec) {
                DuplicatePacketKind duplicateKind =
                    parsed.isRetransmit
                        ? DuplicatePacketKind::LateRetransmitAfterCompleted
                        : DuplicatePacketKind::LateOriginalAfterCompleted;
                if (retired->outcome == RetiredFrameOutcome::Expired) {
                    duplicateKind = DuplicatePacketKind::LateAfterExpired;
                }
                else if (retired->outcome == RetiredFrameOutcome::Rejected) {
                    duplicateKind = DuplicatePacketKind::LateAfterRejected;
                }
                stats_->OnDuplicatePacket(duplicateKind);
            }

            if (outAckInfo &&
                parsed.isRnvp &&
                !parsed.isFec &&
                retired->outcome == RetiredFrameOutcome::Completed) {
                FrameAckInfo ack{};
                ack.valid = true;
                ack.frameId = parsed.frameId;
                ack.streamId = parsed.streamId;
                ack.latestSequence = parsed.sequence;
                ack.receivedChunkCount = parsed.chunkCount;
                ack.missingChunkCount = 0;
                ack.chunkCount = parsed.chunkCount;
                ack.codecType = parsed.codecType;
                ack.keyFrame =
                    (parsed.flags & PacketFlag_KeyFrame) != 0;
                ack.largeFrame =
                    parsed.codecType == CodecType::H264 &&
                    parsed.chunkCount >= kH264LargeAuChunkThreshold;
                *outAckInfo = std::move(ack);
            }

            return std::nullopt;
        }

        auto& frame = pendingFrames_[frameKey];

        if (frame.chunkCount == 0) {
            frame.frameId = parsed.frameId;
            frame.streamId = parsed.streamId;
            frame.codecType = parsed.codecType;

            frame.chunkCount = parsed.chunkCount;
            frame.receivedCount = 0;
            frame.latestSequence = parsed.sequence;
            frame.lastPacketSequence = parsed.sequence;
            frame.lastPacketChunkIndex = parsed.chunkIndex;
            frame.keyFrame =
                (parsed.flags & PacketFlag_KeyFrame) != 0;

            frame.firstReceiveTimeUs = receiveTimeUs;
            frame.sendTimeUs = parsed.sendTimeUs;
            frame.lastUpdateTimeUs = receiveTimeUs;
            frame.recoveryExpireTimeUs = 0;
            frame.recoveryState = FrameRecoveryState::Waiting;

            frame.chunks.resize(parsed.chunkCount);
            frame.received.resize(parsed.chunkCount, false);
            if(comparisonCommon_){
                frame.fecParityGroups.reserve(parsed.chunkCount);
                frame.reservation=2ull*parsed.chunkCount*1200;commonReserved_+=frame.reservation;
                commonPeak_=(std::max)(commonPeak_,commonReserved_);
                if(commonObserver_){CommonEvent e=audit;e.event="reserve";e.eventUs=receiveTimeUs;
                    CommonSnapshot(e);commonObserver_(e);}
            }
        }

        if (frame.chunkCount != parsed.chunkCount || (comparisonCommon_ && frame.codecType!=parsed.codecType)) {
            EmitFrameRecoveryOutcome(
                frame,
                "chunk-count-mismatch",
                "rejected",
                frame.chunkCount - frame.receivedCount,
                receiveTimeUs);
            if (stats_) {
                stats_->OnDroppedFrame();
            }

            audit.outcome="chunk_count_mismatch";
            if(comparisonCommon_)RetireFrame(frameKey,frame,RetiredFrameOutcome::Rejected,receiveTimeUs);
            pendingFrames_.erase(frameKey);
            return std::nullopt;
        }

        auto rejectExpired=[&](const char* reason){
            if(!comparisonCommon_)return false;
            const auto now=CommonNow();const bool expired=CommonExpired(frame,now);
            if(std::strcmp(reason,"publication_deadline")==0)audit.publishCheckUs=now;
            audit.deadlineUs=frame.recoveryExpireTimeUs;audit.captureKnown=frame.captureTimeKnown;
            if(!expired)return false;
            audit.outcome=reason;
            EmitFrameRecoveryOutcome(frame,reason,"expired",frame.chunkCount-frame.receivedCount,now);
            RetireFrame(frameKey,frame,RetiredFrameOutcome::Expired,now);pendingFrames_.erase(frameKey);
            if(outAckInfo)*outAckInfo={};return true;
        };
        if(rejectExpired("apply_deadline"))return std::nullopt;
        if (parsed.isFec) {
            audit.outcome="fec_ignored";
            if (StoreFecParity(frame, parsed)) {
                audit.outcome="fec_stored";
                frame.fecParityPackets++;
                if (stats_) {
                    stats_->OnFecParityPacket();
                }
                EmitFrameRecoveryOutcome(
                    frame,
                    "fec-parity",
                    "pending",
                    frame.chunkCount - frame.receivedCount,
                    receiveTimeUs);
            }
            UpdateFrameArrivalTiming(frame, receiveTimeUs);

            const uint32_t fecRecoveredChunks =
                TryRecoverMissingChunksWithFec(frame);
            if (fecRecoveredChunks > 0) {
                frame.fecRecoveredChunks += fecRecoveredChunks;
                if (stats_) {
                    stats_->OnFecRecoveredFrame(fecRecoveredChunks);
                }
                EmitFrameRecoveryOutcome(
                    frame,
                    "fec-recovered",
                    "pending",
                    frame.chunkCount - frame.receivedCount,
                    receiveTimeUs);
            }

            if(rejectExpired("post_recovery_deadline"))return std::nullopt;
            if (outAckInfo && parsed.isRnvp) {
                *outAckInfo = BuildAckInfoFromPendingFrame(frame);
            }

            if (frame.receivedCount == frame.chunkCount) {
                auto completed = TryBuildFrame(frame, receiveTimeUs);
                if(rejectExpired("publication_deadline"))return std::nullopt;
                audit.outcome=completed?"completed":"invalid_au";
                if(!completed&&comparisonCommon_&&outAckInfo)*outAckInfo={};

                if (frame.nackSent && completed && stats_) {
                    stats_->OnDeadlineNackRecoveredFrame();
                }
                frame.recoveryState = FrameRecoveryState::Recovered;
                EmitFrameRecoveryOutcome(
                    frame,
                    completed ? "completed" : "rejected",
                    completed ? "completed" : "rejected",
                    0,
                    receiveTimeUs);

                RetireFrame(
                    frameKey,
                    frame,
                    completed
                        ? RetiredFrameOutcome::Completed
                        : RetiredFrameOutcome::Rejected,
                    receiveTimeUs);
                pendingFrames_.erase(frameKey);

                if (completed && stats_) {
                    stats_->OnFrameCompleted(
                        completed->frameId,
                        static_cast<uint64_t>(completed->data.size()),
                        completed->sendTimeUs,
                        completed->receiveTimeUs
                    );
                }

                return completed;
            }

            return std::nullopt;
        }

        frame.lastPacketSequence = parsed.sequence;
        frame.lastPacketChunkIndex = parsed.chunkIndex;

        if (frame.received[parsed.chunkIndex]) {
            audit.outcome="duplicate";
            if (parsed.isRetransmit) {
                frame.retransmitDuplicatePackets++;
                frame.lastRetransmitSequence = parsed.sequence;
                frame.lastRetransmitChunkIndex = parsed.chunkIndex;
                if (parsed.isEmergencyRepair) {
                    frame.emergencyRepairDuplicatePackets++;
                }
                EmitFrameRecoveryOutcome(
                    frame,
                    "retransmit-duplicate",
                    "pending",
                    frame.chunkCount - frame.receivedCount,
                    receiveTimeUs,
                    parsed.sequence,
                    parsed.chunkIndex,
                    true,
                    parsed.isEmergencyRepair);
            }
            if (stats_) {
                stats_->OnDuplicatePacket(
                    parsed.isRetransmit
                        ? DuplicatePacketKind::Retransmit
                        : DuplicatePacketKind::Original);
            }

            if (outAckInfo && parsed.isRnvp) {
                *outAckInfo = BuildAckInfoFromPendingFrame(frame);
            }

            return std::nullopt;
        }

        if (frame.nackSent) {
            frame.postNackReceivedChunks++;
        }
        if (parsed.isRetransmit) {
            frame.retransmitReceivedChunks++;
            frame.lastRetransmitSequence = parsed.sequence;
            frame.lastRetransmitChunkIndex = parsed.chunkIndex;
            if (parsed.isEmergencyRepair) {
                frame.emergencyRepairReceivedChunks++;
            }
            EmitFrameRecoveryOutcome(
                frame,
                "retransmit-arrived",
                "pending",
                frame.chunkCount - frame.receivedCount,
                receiveTimeUs,
                parsed.sequence,
                parsed.chunkIndex,
                true,
                parsed.isEmergencyRepair);
        }

        audit.outcome="data_stored";
        frame.chunks[parsed.chunkIndex].assign(
            parsed.payload,
            parsed.payload + parsed.payloadSize
        );

        frame.received[parsed.chunkIndex] = true;
        frame.receivedCount++;
        frame.latestSequence = parsed.sequence;
        UpdateFrameArrivalTiming(frame, receiveTimeUs);

        const uint32_t fecRecoveredChunks =
            TryRecoverMissingChunksWithFec(frame);
        if (fecRecoveredChunks > 0) {
            frame.fecRecoveredChunks += fecRecoveredChunks;
            if (stats_) {
                stats_->OnFecRecoveredFrame(fecRecoveredChunks);
            }
            EmitFrameRecoveryOutcome(
                frame,
                "fec-recovered",
                "pending",
                frame.chunkCount - frame.receivedCount,
                receiveTimeUs);
        }

        if(rejectExpired("post_recovery_deadline"))return std::nullopt;
        if (outAckInfo && parsed.isRnvp) {
            *outAckInfo = BuildAckInfoFromPendingFrame(frame);
        }

        if (frame.receivedCount == frame.chunkCount) {
            auto completed = TryBuildFrame(frame, receiveTimeUs);
                if(rejectExpired("publication_deadline"))return std::nullopt;
                audit.outcome=completed?"completed":"invalid_au";
                if(!completed&&comparisonCommon_&&outAckInfo)*outAckInfo={};

            if (frame.nackSent && completed && stats_) {
                stats_->OnDeadlineNackRecoveredFrame();
            }
            if (frame.keySmallMissingDeadlineRescueCount > 0 && stats_) {
                stats_->OnH264KeySmallMissingDeadlineRescueOutcome(
                    frame.keySmallMissingDeadlineRescueMissingChunks,
                    completed.has_value(),
                    !completed.has_value());
            }
            frame.recoveryState = FrameRecoveryState::Recovered;
            EmitFrameRecoveryOutcome(
                frame,
                completed ? "completed" : "rejected",
                completed ? "completed" : "rejected",
                0,
                receiveTimeUs);

            RetireFrame(
                frameKey,
                frame,
                completed
                    ? RetiredFrameOutcome::Completed
                    : RetiredFrameOutcome::Rejected,
                receiveTimeUs);
            pendingFrames_.erase(frameKey);

            if (completed && stats_) {
                stats_->OnFrameCompleted(
                    completed->frameId,
                    static_cast<uint64_t>(completed->data.size()),
                    completed->sendTimeUs,
                    completed->receiveTimeUs
                );
            }

            return completed;
        }

        return std::nullopt;
    }

    std::vector<FrameAckInfo> FrameReassembler::CollectExpiredAckInfos(
        uint64_t nowUs,
        uint64_t deadlineUs,
        uint64_t nackIntervalUs,
        uint32_t maxNacksPerFrame
    ) {
        FrameRecoveryActions actions = CollectRecoveryActions(
            nowUs,
            deadlineUs,
            nackIntervalUs,
            kDefaultRecoveryExpireUs,
            0,
            maxNacksPerFrame
        );

        return std::move(actions.nackAckInfos);
    }

    FrameRecoveryActions FrameReassembler::CollectRecoveryActions(
        uint64_t nowUs,
        uint64_t nackDeadlineUs,
        uint64_t nackIntervalUs,
        uint64_t recoveryExpireUs,
        uint64_t minRecoverySlackUs,
        uint32_t maxNacksPerFrame
    ) {
        FrameRecoveryActions actions;

        std::lock_guard<std::mutex> lock(mutex_);
        if(comparisonCommon_)nowUs=CommonNow();

        CleanupOldFrames(nowUs);

        for (auto it = pendingFrames_.begin(); it != pendingFrames_.end();) {
            const uint64_t frameKey = it->first;
            PendingFrame& frame = it->second;

            if (frame.chunkCount == 0 ||
                frame.receivedCount >= frame.chunkCount ||
                frame.firstReceiveTimeUs == 0) {
                ++it;
                continue;
            }

            const bool h264Frame = frame.codecType == CodecType::H264;
            const bool largeH264Frame =
                h264Frame &&
                frame.chunkCount >= kH264LargeAuChunkThreshold;
            const bool protectedH264Frame =
                h264Frame && (frame.keyFrame || largeH264Frame);
            const bool capturePolicy=h264Frame&&h264CaptureRecoveryWindowUs_!=0;
            const bool passiveIdr=capturePolicy&&frame.keyFrame&&h264IdrPassiveCompletion_;

            uint64_t effectiveRecoveryExpireUs = recoveryExpireUs;
            if (h264Frame && !protectedH264Frame) {
                effectiveRecoveryExpireUs =
                    (std::min)(
                        effectiveRecoveryExpireUs,
                        kH264DeltaRecoveryExpireUs);
            }
            if (largeH264Frame) {
                effectiveRecoveryExpireUs += kH264LargeRecoveryExtraUs;
            }
            if (frame.keyFrame && h264Frame) {
                effectiveRecoveryExpireUs += kH264KeyRecoveryExtraUs;
            }

            if (frame.recoveryExpireTimeUs == 0) {
                uint64_t recoveryBaseTimeUs = frame.sendTimeUs;
                if (recoveryBaseTimeUs == 0 ||
                    frame.firstReceiveTimeUs < recoveryBaseTimeUs) {
                    recoveryBaseTimeUs = frame.firstReceiveTimeUs;
                }
                frame.recoveryExpireTimeUs =
                    recoveryBaseTimeUs + effectiveRecoveryExpireUs;
            }
            if(capturePolicy) UpdateCaptureDeadline(frame);

            const bool keyH264Frame = frame.keyFrame && h264Frame;
            const uint32_t effectiveMaxNacksPerFrame =
                keyH264Frame
                ? maxNacksPerFrame + kH264KeyExtraNacks
                : maxNacksPerFrame;

            FrameAckInfo pendingAckInfo = BuildAckInfoFromPendingFrame(frame);
            const bool smallMissingH264KeyFrame =
                keyH264Frame &&
                pendingAckInfo.valid &&
                pendingAckInfo.missingChunkCount > 0 &&
                pendingAckInfo.missingChunkCount <=
                    kH264KeySmallMissingChunkThreshold;
            const bool tinyMissingH264KeyFrame =
                smallMissingH264KeyFrame &&
                pendingAckInfo.missingChunkCount <=
                    kH264KeyTinyMissingChunkThreshold;
            const bool earlyTinyMissingH264KeyFrame =
                H264KeyTinyEarlyNackEnabled() &&
                tinyMissingH264KeyFrame &&
                pendingAckInfo.missingChunkCount == 1 &&
                !HasRecoverableFecParity(frame);
            const uint64_t effectiveNackDeadlineUs =
                earlyTinyMissingH264KeyFrame
                ? (std::min)(
                    nackDeadlineUs,
                    kH264KeyTinyEarlyMissingNackDeadlineUs)
                : (tinyMissingH264KeyFrame
                ? (std::min)(
                    nackDeadlineUs,
                    kH264KeyTinyMissingNackDeadlineUs)
                : (
                    keyH264Frame
                    ? (std::min)(nackDeadlineUs, kH264KeyNackDeadlineUs)
                    : nackDeadlineUs));
            const uint64_t effectiveNackIntervalUs =
                earlyTinyMissingH264KeyFrame
                ? (std::min)(
                    nackIntervalUs,
                    kH264KeyTinyEarlyMissingNackIntervalUs)
                : (tinyMissingH264KeyFrame
                ? (std::min)(
                    nackIntervalUs,
                    kH264KeyTinyMissingNackIntervalUs)
                : (
                    keyH264Frame
                    ? (std::min)(nackIntervalUs, kH264KeyNackIntervalUs)
                    : nackIntervalUs));

            bool expiredByLifetime =
                nowUs >= frame.recoveryExpireTimeUs;
            if (expiredByLifetime && !capturePolicy &&
                smallMissingH264KeyFrame &&
                frame.keySmallMissingDeadlineRescueCount <
                    kH264KeySmallMissingMaxDeadlineRescues &&
                nowUs - frame.recoveryExpireTimeUs <=
                    kH264KeySmallMissingLateRescueWindowUs) {
                frame.recoveryExpireTimeUs +=
                    tinyMissingH264KeyFrame
                    ? kH264KeyTinyMissingDeadlineRescueUs
                    : kH264KeySmallMissingDeadlineRescueUs;
                frame.keySmallMissingDeadlineRescueCount++;
                frame.keySmallMissingDeadlineRescueMissingChunks =
                    pendingAckInfo.missingChunkCount;
                if (stats_) {
                    stats_->OnH264KeySmallMissingDeadlineRescue(
                        pendingAckInfo.missingChunkCount);
                }
                expiredByLifetime = false;
                EmitFrameRecoveryOutcome(
                    frame,
                    "keyframe-small-missing-deadline-rescue",
                    "pending",
                    pendingAckInfo.missingChunkCount,
                    nowUs);
            }

            const uint64_t effectiveMinRecoverySlackUs = minRecoverySlackUs;
            const bool notEnoughRecoverySlack =
                effectiveMinRecoverySlackUs > 0 &&
                nowUs + effectiveMinRecoverySlackUs >=
                    frame.recoveryExpireTimeUs;
            const uint64_t recoverySlackUs =
                frame.recoveryExpireTimeUs > nowUs
                ? frame.recoveryExpireTimeUs - nowUs
                : 0;
            const bool lastChanceTinyKeyRepair =
                !passiveIdr && H264KeyTinyLastChanceEnabled() &&
                !expiredByLifetime &&
                notEnoughRecoverySlack &&
                tinyMissingH264KeyFrame &&
                pendingAckInfo.missingChunkCount == 1 &&
                frame.nackCount >= 2 &&
                frame.nackCount <= effectiveMaxNacksPerFrame &&
                recoverySlackUs >= kH264KeyTinyLastChanceMinSlackUs &&
                recoverySlackUs <= kH264KeyTinyLastChanceMaxSlackUs &&
                !HasRecoverableFecParity(frame);
            if (lastChanceTinyKeyRepair) {
                frame.lastNackTimeUs = nowUs;
                frame.nackCount++;
                frame.nackSent = true;
                frame.lastNackMissingChunks =
                    pendingAckInfo.missingChunkCount;
                frame.keyTinyLastChanceNackSent = true;
                frame.keyTinyLastChanceMissingChunks =
                    pendingAckInfo.missingChunkCount;
                frame.keyTinyLastChanceSlackUs = recoverySlackUs;
                frame.nackRequestedChunks +=
                    static_cast<uint32_t>(
                        pendingAckInfo.missingChunkIndices.size());
                frame.recoveryState = FrameRecoveryState::NackSent;
                actions.predictedUsefulNackCount++;
                actions.requestedChunkBudget +=
                    pendingAckInfo.missingChunkCount;
                if (stats_) {
                    stats_->OnNackShapingDecision(
                        "last-chance-key-tiny",
                        pendingAckInfo.missingChunkCount,
                        pendingAckInfo.missingChunkCount,
                        true);
                }
                EmitFrameRecoveryOutcome(
                    frame,
                    "nack-sent-last-chance-key-tiny",
                    "pending",
                    pendingAckInfo.missingChunkCount,
                    nowUs);
                actions.nackAckInfos.push_back(std::move(pendingAckInfo));
                ++it;
                continue;
            }

            const bool passiveDelta=DeltaRequestsStopped(frame,nowUs,minRecoverySlackUs);
            if (expiredByLifetime || (notEnoughRecoverySlack&&!passiveIdr&&!passiveDelta)) {
                const FrameAckInfo expiredInfo =
                    pendingAckInfo;

                actions.expiredFrameCount++;
                actions.expiredAfterNackCount += frame.nackSent ? 1 : 0;
                actions.expiredMissingChunkCount +=
                    expiredInfo.missingChunkCount;
                actions.lastExpiredFrameId = frame.frameId;
                actions.lastExpiredStreamId = frame.streamId;
                actions.lastExpiredCodecType = expiredInfo.codecType;
                actions.lastExpiredKeyFrame = expiredInfo.keyFrame;

                frame.recoveryState = FrameRecoveryState::Expired;
                EmitFrameRecoveryOutcome(
                    frame,
                    expiredByLifetime ? "expired" : "expired-no-slack",
                    "expired",
                    expiredInfo.missingChunkCount,
                    nowUs);

                if (stats_) {
                    stats_->OnDeadlineNackExpiredFrame(
                        expiredInfo.missingChunkCount,
                        frame.nackSent,
                        expiredInfo.codecType,
                        expiredInfo.keyFrame,
                        expiredInfo.largeFrame
                    );
                    if (frame.keySmallMissingDeadlineRescueCount > 0) {
                        stats_->OnH264KeySmallMissingDeadlineRescueOutcome(
                            frame.keySmallMissingDeadlineRescueMissingChunks,
                            false,
                            false);
                    }
                }

                RetireFrame(
                    frameKey,
                    frame,
                    RetiredFrameOutcome::Expired,
                    nowUs);
                it = pendingFrames_.erase(it);
                continue;
            }

            // Too late for a new round trip is not too late for an original
            // fragment already in flight. Keep only to the same hard deadline.
            if(passiveDelta){++it;continue;}
            if(passiveIdr&&notEnoughRecoverySlack){
                if(!frame.passiveWaitLogged){
                    EmitFrameRecoveryOutcome(frame,"idr-passive-wait","pending",pendingAckInfo.missingChunkCount,nowUs);
                    frame.passiveWaitLogged=true;
                }
                ++it;continue;
            }
            // Holding requests must not retire fragments or consume retry slots.
            // Expiration and passive retention above remain independent.
            if(capturePolicy&&h264RequireCaptureForMissingAck_&&!frame.captureTimeKnown){
                if(!frame.captureRequestHeldLogged){
                    EmitFrameRecoveryOutcome(frame,"missing-request-held-capture-unknown","pending",pendingAckInfo.missingChunkCount,nowUs);
                    frame.captureRequestHeldLogged=true;
                }
                ++it;continue;
            }
            if (frame.nackCount >= effectiveMaxNacksPerFrame ||
                nowUs <= frame.firstReceiveTimeUs ||
                nowUs - frame.firstReceiveTimeUs < effectiveNackDeadlineUs) {
                ++it;
                continue;
            }

            if (frame.lastNackTimeUs != 0 &&
                nowUs > frame.lastNackTimeUs &&
                nowUs - frame.lastNackTimeUs < effectiveNackIntervalUs) {
                ++it;
                continue;
            }

            FrameAckInfo ackInfo = BuildAckInfoFromPendingFrame(frame);
            if (!ackInfo.valid || ackInfo.missingChunkCount == 0) {
                ++it;
                continue;
            }

            if (ShouldSuppressNackForFecGrace(
                    frame,
                    ackInfo,
                    nowUs,
                    minRecoverySlackUs)) {
                frame.fecGraceSuppressionCount++;
                frame.lastNackTimeUs = nowUs;
                actions.suppressedFrameCount++;
                actions.suppressedMissingChunkCount +=
                    ackInfo.missingChunkCount;
                if (stats_) {
                    stats_->OnNackSuppressed(
                        "fec-grace",
                        ackInfo.missingChunkCount);
                }
                EmitFrameRecoveryOutcome(
                    frame,
                    "nack-suppressed-fec-grace",
                    "pending",
                    ackInfo.missingChunkCount,
                    nowUs);
                if (effectiveNackIntervalUs > kNackFecGraceUs) {
                    frame.lastNackTimeUs =
                        nowUs - effectiveNackIntervalUs + kNackFecGraceUs;
                }
                ++it;
                continue;
            }

            if (ShouldDeferNackForLikelyArrival(
                    frame,
                    ackInfo,
                    nowUs,
                    minRecoverySlackUs)) {
                frame.likelyArrivalSuppressionCount++;
                frame.lastNackTimeUs = nowUs;
                actions.suppressedFrameCount++;
                actions.suppressedMissingChunkCount +=
                    ackInfo.missingChunkCount;
                actions.deferredLikelyArrivalCount++;
                if (stats_) {
                    stats_->OnNackSuppressed(
                        "likely-arrival",
                        ackInfo.missingChunkCount);
                    stats_->OnNackShapingDecision(
                        "deferred-likely-arrival",
                        ackInfo.missingChunkCount,
                        0,
                        false);
                }
                EmitFrameRecoveryOutcome(
                    frame,
                    "nack-deferred-likely-arrival",
                    "pending",
                    ackInfo.missingChunkCount,
                    nowUs);
                if (effectiveNackIntervalUs > kNackLikelyArrivalGraceUs) {
                    frame.lastNackTimeUs =
                        nowUs - effectiveNackIntervalUs +
                            kNackLikelyArrivalGraceUs;
                }
                ++it;
                continue;
            }

            const uint32_t requestedChunkBudget =
                CalculateNackRequestedChunkBudget(
                    frame,
                    nowUs,
                    minRecoverySlackUs);
            if (ShouldSkipNackAsTooLate(
                    frame,
                    ackInfo,
                    nowUs,
                    minRecoverySlackUs,
                    requestedChunkBudget)) {
                if(DeltaPassiveEligible(frame)){
                    EnterDeltaPassive(frame,"predicted_too_late",nowUs);
                    ++it;continue;
                }
                actions.suppressedFrameCount++;
                actions.suppressedMissingChunkCount +=
                    ackInfo.missingChunkCount;
                actions.skippedTooLateCount++;
                actions.expiredFrameCount++;
                actions.expiredAfterNackCount += frame.nackSent ? 1 : 0;
                actions.expiredMissingChunkCount +=
                    ackInfo.missingChunkCount;
                actions.lastExpiredFrameId = frame.frameId;
                actions.lastExpiredStreamId = frame.streamId;
                frame.recoveryState = FrameRecoveryState::Expired;
                if (stats_) {
                    stats_->OnNackSuppressed(
                        "too-late",
                        ackInfo.missingChunkCount);
                    stats_->OnNackShapingDecision(
                        "skipped-too-late",
                        ackInfo.missingChunkCount,
                        requestedChunkBudget,
                        false);
                    stats_->OnDeadlineNackExpiredFrame(
                        ackInfo.missingChunkCount,
                        frame.nackSent,
                        ackInfo.codecType,
                        ackInfo.keyFrame,
                        ackInfo.largeFrame);
                    if (frame.keySmallMissingDeadlineRescueCount > 0) {
                        stats_->OnH264KeySmallMissingDeadlineRescueOutcome(
                            frame.keySmallMissingDeadlineRescueMissingChunks,
                            false,
                            false);
                    }
                }
                EmitFrameRecoveryOutcome(
                    frame,
                    "nack-skipped-too-late",
                    "expired",
                    ackInfo.missingChunkCount,
                    nowUs);
                RetireFrame(
                    frameKey,
                    frame,
                    RetiredFrameOutcome::Expired,
                    nowUs);
                it = pendingFrames_.erase(it);
                continue;
            }

            frame.lastNackTimeUs = nowUs;
            frame.nackCount++;
            frame.nackSent = true;
            frame.lastNackMissingChunks = ackInfo.missingChunkCount;
            frame.nackRequestedChunks +=
                static_cast<uint32_t>(ackInfo.missingChunkIndices.size());
            frame.recoveryState = FrameRecoveryState::NackSent;
            actions.predictedUsefulNackCount++;
            actions.requestedChunkBudget +=
                (std::min)(
                    ackInfo.missingChunkCount,
                    requestedChunkBudget);
            const bool earlyTinyKeyNack =
                H264KeyTinyEarlyNackEnabled() &&
                keyH264Frame &&
                ackInfo.missingChunkCount == 1 &&
                !HasRecoverableFecParity(frame);
            if (stats_) {
                stats_->OnNackShapingDecision(
                    earlyTinyKeyNack
                        ? "key-tiny-early"
                        : "predicted-useful",
                    ackInfo.missingChunkCount,
                    (std::min)(
                        ackInfo.missingChunkCount,
                        requestedChunkBudget),
                    true);
            }
            EmitFrameRecoveryOutcome(
                frame,
                earlyTinyKeyNack
                    ? "nack-sent-key-tiny-early"
                    : "nack-sent",
                "pending",
                ackInfo.missingChunkCount,
                nowUs);
            actions.nackAckInfos.push_back(std::move(ackInfo));
            ++it;
        }

        return actions;
    }

    void FrameReassembler::Clear() {
        std::lock_guard<std::mutex> lock(mutex_);

        if(comparisonCommon_){const auto now=CommonNow();
            for(const auto& [key,f]:pendingFrames_)CommonRelease(f,"clear",now);
            commonTombstones_.clear();commonBlockedUntil_=0;
        }
        pendingFrames_.clear();
        if(comparisonCommon_&&commonObserver_){CommonEvent e;e.event="clear";e.eventUs=CommonNow();CommonSnapshot(e);commonObserver_(e);}
        recentlyCompletedFrames_.clear();
        recentlyCompletedFrameSet_.clear();
        retiredFrames_.clear();
        retiredFrameIndex_.clear();

        hasLastRnvpSequence_ = false;
        lastRnvpSequence_ = 0;
        pendingMissingRnvpSequences_.clear();
    }

    void FrameReassembler::UpdateCaptureDeadline(PendingFrame& frame) const {
        // Until chunk zero arrives, send time is only an upper bound on
        // capture time. Tighten when the received V3 header is available;
        // never infer the capture time from simulator truth.
        uint64_t base=frame.sendTimeUs?frame.sendTimeUs:frame.firstReceiveTimeUs;
        frame.captureTimeKnown=false;
        if(!frame.chunks.empty()&&frame.received[0]&&frame.chunks[0].size()>=kH264AccessUnitPayloadHeaderV3Size){
            // The full-AU decoder rejects partial payloads. Read only
            // the fixed V3 timing fields here; CRC/NAL checks still run
            // on the completed AU before it can reach the decoder.
            const auto* header=frame.chunks[0].data();
            const auto capture=ReadU64BE(header+40);
            if(ReadU32BE(header)==kH264AccessUnitPayloadMagicV3&&ReadU32BE(header+4)==frame.frameId&&capture>0&&capture<=base){
                base=capture;
                frame.captureTimeKnown=true;
            }
        }
        const uint64_t window=comparisonCommon_?190000:frame.keyFrame&&h264IdrReferenceWindowUs_?
            h264IdrReferenceWindowUs_:h264CaptureRecoveryWindowUs_;
        frame.recoveryExpireTimeUs=base+window;
    }

    bool FrameReassembler::DeltaPassiveEligible(const PendingFrame& frame) const {
        return comparisonCommon_&&h264DeltaPassiveCompletion_&&h264CaptureRecoveryWindowUs_&&
            frame.codecType==CodecType::H264&&!frame.keyFrame&&frame.captureTimeKnown;
    }

    void FrameReassembler::EnterDeltaPassive(PendingFrame& frame,const char* reason,uint64_t nowUs) {
        if(frame.deltaPassive||!DeltaPassiveEligible(frame)||nowUs>=frame.recoveryExpireTimeUs)return;
        frame.deltaPassive=true;
        // Waiting does not consume a NACK attempt, expire the frame, or request an IDR.
        EmitFrameRecoveryOutcome(frame,"delta-passive-enter",reason,frame.chunkCount-frame.receivedCount,nowUs);
        if(commonObserver_){
            CommonEvent e;e.event="delta_passive_enter";e.outcome=reason;e.eventUs=nowUs;
            e.streamId=frame.streamId;e.frameId=frame.frameId;e.chunkCount=frame.chunkCount;
            e.captureKnown=frame.captureTimeKnown;e.deadlineUs=frame.recoveryExpireTimeUs;
            CommonSnapshot(e);commonObserver_(e);
        }
    }

    bool FrameReassembler::DeltaRequestsStopped(PendingFrame& frame,uint64_t nowUs,uint64_t minSlackUs) {
        if(!DeltaPassiveEligible(frame))return false;
        if(nowUs>=frame.recoveryExpireTimeUs)return true; // Hard expiry remains the caller's responsibility.
        if(frame.recoveryExpireTimeUs-nowUs<=(std::max)(minSlackUs,uint64_t{12000}))
            EnterDeltaPassive(frame,"request_slack",nowUs);
        return frame.deltaPassive;
    }

    bool FrameReassembler::ApproveMissingAck(FrameAckInfo& info,uint64_t nowUs,uint64_t minSlackUs) {
        std::lock_guard<std::mutex> lock(mutex_);
        if(comparisonCommon_)nowUs=CommonNow();
        if(!info.valid)return false;
        if(!info.missingChunkCount||!h264CaptureRecoveryWindowUs_||info.codecType!=CodecType::H264)return true;
        auto it=pendingFrames_.find(MakeFrameKey(info.streamId,info.frameId));
        if(it==pendingFrames_.end())return false; // retired/completed since collection
        auto& frame=it->second;
        UpdateCaptureDeadline(frame); // also valid before the first recovery timer tick
        info=BuildAckInfoFromPendingFrame(frame);
        if(!info.missingChunkCount)return false;
        if(DeltaRequestsStopped(frame,nowUs,minSlackUs)){
            EmitFrameRecoveryOutcome(frame,"missing-ack-suppressed-delta-passive","pending",info.missingChunkCount,nowUs);
            return false;
        }
        if(h264RequireCaptureForMissingAck_&&!frame.captureTimeKnown){
            EmitFrameRecoveryOutcome(frame,"missing-ack-held-capture-unknown","pending",info.missingChunkCount,nowUs);
            return false;
        }
        if(nowUs>=frame.recoveryExpireTimeUs||frame.recoveryExpireTimeUs-nowUs<=minSlackUs){
            EmitFrameRecoveryOutcome(frame,"missing-ack-suppressed-deadline","pending",info.missingChunkCount,nowUs);
            return false;
        }
        EmitFrameRecoveryOutcome(frame,"missing-ack-approved-deadline","pending",info.missingChunkCount,nowUs);
        return true;
    }

    bool FrameReassembler::RefreshNackAckInfo(
        const FrameAckInfo& candidate,
        uint64_t nowUs,
        uint64_t minRecoverySlackUs,
        FrameAckInfo& outAckInfo
    ) {
        std::lock_guard<std::mutex> lock(mutex_);
        if(comparisonCommon_)nowUs=CommonNow();

        const uint64_t frameKey =
            MakeFrameKey(candidate.streamId, candidate.frameId);
        const auto pending = pendingFrames_.find(frameKey);
        if (pending == pendingFrames_.end()) {
            if (stats_) {
                const char* reason =
                    FindRetiredFrame(frameKey) != nullptr
                    ? "preflight-retired"
                    : "preflight-missing-frame";
                stats_->OnNackSuppressed(
                    reason,
                    candidate.missingChunkCount);
            }
            return false;
        }

        PendingFrame& frame = pending->second;
        if(comparisonCommon_)UpdateCaptureDeadline(frame);
        outAckInfo = BuildAckInfoFromPendingFrame(frame);
        if(DeltaRequestsStopped(frame,nowUs,minRecoverySlackUs)){
            EmitFrameRecoveryOutcome(frame,"nack-suppressed-preflight-delta-passive","pending",outAckInfo.missingChunkCount,nowUs);
            return false;
        }
        // A candidate collected earlier may cross the cutoff before ACK dispatch.
        if(h264CaptureRecoveryWindowUs_&&h264IdrPassiveCompletion_&&frame.codecType==CodecType::H264&&frame.keyFrame&&
            frame.recoveryExpireTimeUs&&
            (nowUs>=frame.recoveryExpireTimeUs||frame.recoveryExpireTimeUs-nowUs<=minRecoverySlackUs)){
            EmitFrameRecoveryOutcome(frame,"nack-suppressed-preflight-passive","pending",outAckInfo.missingChunkCount,nowUs);
            return false;
        }
        if (!outAckInfo.valid || outAckInfo.missingChunkCount == 0) {
            if (stats_) {
                stats_->OnNackSuppressed(
                    "preflight-completed",
                    candidate.missingChunkCount);
            }
            EmitFrameRecoveryOutcome(
                frame,
                "nack-suppressed-preflight-completed",
                "pending",
                0,
                nowUs);
            return false;
        }

        if (outAckInfo.missingChunkCount < candidate.missingChunkCount &&
            stats_) {
            stats_->OnNackSuppressed(
                "preflight-shrunk",
                candidate.missingChunkCount - outAckInfo.missingChunkCount);
        }

        if (ShouldSuppressNackForFecGrace(
                frame,
                outAckInfo,
                nowUs,
                minRecoverySlackUs)) {
            frame.fecGraceSuppressionCount++;
            frame.lastNackTimeUs = nowUs;
            if (stats_) {
                stats_->OnNackSuppressed(
                    "preflight-fec-grace",
                    outAckInfo.missingChunkCount);
            }
            EmitFrameRecoveryOutcome(
                frame,
                "nack-suppressed-preflight-fec-grace",
                "pending",
                outAckInfo.missingChunkCount,
                nowUs);
            return false;
        }

        if (ShouldDeferNackForLikelyArrival(
                frame,
                outAckInfo,
                nowUs,
                minRecoverySlackUs)) {
            frame.likelyArrivalSuppressionCount++;
            frame.lastNackTimeUs = nowUs;
            if (stats_) {
                stats_->OnNackSuppressed(
                    "preflight-likely-arrival",
                    outAckInfo.missingChunkCount);
                stats_->OnNackShapingDecision(
                    "preflight-deferred-likely-arrival",
                    outAckInfo.missingChunkCount,
                    0,
                    false);
            }
            EmitFrameRecoveryOutcome(
                frame,
                "nack-deferred-preflight-likely-arrival",
                "pending",
                outAckInfo.missingChunkCount,
                nowUs);
            return false;
        }

        return true;
    }

    bool FrameReassembler::TryParseDataPacket(
        const uint8_t* packetData,
        size_t packetSize,
        ParsedDataPacket& outPacket
    ) const {
        if (!packetData || packetSize < 4) {
            return false;
        }

        const uint32_t magic = ReadU32BE(packetData);

        // ============================================================
        // Legacy PacketHeader
        // ============================================================
        if (magic == kPacketMagic) {
            PacketHeader header;
            if (!DecodeHeader(packetData, packetSize, header)) {
                return false;
            }

            outPacket.isRnvp = false;
            outPacket.sequence = 0;
            outPacket.streamId = 0;

            outPacket.frameId = header.frameId;
            outPacket.chunkIndex = header.chunkIndex;
            outPacket.chunkCount = header.chunkCount;
            outPacket.sendTimeUs = header.sendTimeUs;

            outPacket.payloadSize = header.payloadSize;
            outPacket.flags = header.flags;

            outPacket.codecType = CodecType::Unknown;
            outPacket.payload = packetData + kPacketHeaderSize;

            return true;
        }

        // ============================================================
        // RNVP v1 PacketHeader
        // ============================================================
        if (magic == kRnvpMagic) {
            RnvpHeaderV1 header;
            if (!DecodeRnvpHeaderV1(packetData, packetSize, header)) {
                return false;
            }

            const PacketType packetType =
                static_cast<PacketType>(header.packetType);

            // FrameReassemblerはData専用。
            // ACK / Ping / Pong / Control はUdpReceiver側で処理する。
            if (!IsMediaPacket(packetType)) {
                return false;
            }

            outPacket.isRnvp = true;
            outPacket.isFec = packetType == PacketType::Fec;
            outPacket.isRetransmit =
                HasPacketFlag(header.flags, PacketFlag_Retransmit);
            outPacket.isEmergencyRepair =
                outPacket.isRetransmit &&
                HasPacketFlag(header.flags, PacketFlag_EmergencyRepair);
            outPacket.sequence = header.sequence;
            outPacket.streamId = header.streamId;

            outPacket.frameId = header.frameId;
            outPacket.chunkIndex = header.chunkIndex;
            outPacket.chunkCount = header.chunkCount;
            outPacket.sendTimeUs = header.sendTimeUs;

            outPacket.payloadSize = header.payloadSize;
            outPacket.flags = header.flags;

            outPacket.codecType = static_cast<CodecType>(header.codecType);
            outPacket.payload = packetData + kRnvpHeaderV1Size;

            if (outPacket.isFec) {
                FecPayloadHeader fecHeader{};
                if (!DecodeFecPayloadHeader(
                    outPacket.payload,
                    header.payloadSize,
                    fecHeader)) {
                    return false;
                }

                const uint32_t groupStart = header.chunkIndex;
                const uint32_t groupEnd =
                    groupStart + fecHeader.protectedChunkCount;
                if (fecHeader.protectedChunkCount == 0 ||
                    groupStart >= header.chunkCount ||
                    groupEnd > header.chunkCount) {
                    return false;
                }

                const size_t expectedChunkCount =
                    (static_cast<size_t>(fecHeader.framePayloadBytes) +
                        kMaxUdpPayloadSize - 1) /
                    kMaxUdpPayloadSize;
                if (expectedChunkCount == 0 ||
                    expectedChunkCount != header.chunkCount) {
                    return false;
                }

                outPacket.fecFramePayloadBytes =
                    fecHeader.framePayloadBytes;
                outPacket.fecParityPayloadBytes =
                    fecHeader.parityPayloadBytes;
                outPacket.fecProtectedChunkCount =
                    fecHeader.protectedChunkCount;
                outPacket.payload =
                    packetData + kRnvpHeaderV1Size + kFecPayloadHeaderSize;
                outPacket.payloadSize = fecHeader.parityPayloadBytes;
            }

            return true;
        }

        return false;
    }

    std::optional<CompletedFrame> FrameReassembler::TryBuildFrame(
        PendingFrame& frame,
        uint64_t receiveTimeUs
    ) {
        size_t totalSize = 0;

        for (const auto& chunk : frame.chunks) {
            totalSize += chunk.size();
        }

        CompletedFrame completed;
        completed.frameId = frame.frameId;
        completed.streamId = frame.streamId;
        completed.codecType = frame.codecType;

        completed.sendTimeUs = frame.sendTimeUs;
        completed.receiveTimeUs = receiveTimeUs;

        completed.data.reserve(totalSize);

        for (const auto& chunk : frame.chunks) {
            completed.data.insert(
                completed.data.end(),
                chunk.begin(),
                chunk.end()
            );
        }

        if (!ValidateCompletedFramePayload(completed)) {
            return std::nullopt;
        }

        if(comparisonCommon_&&commonObserver_){CommonEvent e;e.event="au_built";e.eventUs=CommonNow();
            e.streamId=frame.streamId;e.frameId=frame.frameId;e.auCapacity=completed.data.capacity();
            CommonSnapshot(e);commonObserver_(e);}
        return completed;
    }

    bool FrameReassembler::ValidateCompletedFramePayload(
        const CompletedFrame& frame
    ) const {
        if (frame.codecType != CodecType::H264) {
            return true;
        }

        H264AccessUnitPayloadHeader auHeader{};
        if (!DecodeH264AccessUnitPayloadHeader(
                frame.data.data(),
                frame.data.size(),
                auHeader)) {
            if (stats_) {
                stats_->OnH264ReassemblerAuRejected("payload-header-failure");
            }
            static uint32_t logCount = 0;
            if (logCount < 16) {
                OutputDebugStringA(
                    "[FrameReassembler] Dropped H.264 AU: payload header failure.\n");
                ++logCount;
            }
            return false;
        }

        const size_t expectedBytes =
            static_cast<size_t>(auHeader.headerBytes) +
            static_cast<size_t>(auHeader.accessUnitBytes);
        if (frame.data.size() != expectedBytes) {
            if (stats_) {
                stats_->OnH264ReassemblerAuRejected("payload-size-mismatch");
            }
            static uint32_t logCount = 0;
            if (logCount < 16) {
                std::ostringstream oss;
                oss << "[FrameReassembler] Dropped H.264 AU: size mismatch. frameId="
                    << frame.frameId
                    << " bytes=" << frame.data.size()
                    << " expected=" << expectedBytes
                    << "\n";
                OutputDebugStringA(oss.str().c_str());
                ++logCount;
            }
            return false;
        }

        if (auHeader.frameId != frame.frameId) {
            if (stats_) {
                stats_->OnH264ReassemblerAuRejected("frame-id-mismatch");
            }
            static uint32_t logCount = 0;
            if (logCount < 16) {
                std::ostringstream oss;
                oss << "[FrameReassembler] Dropped H.264 AU: frame id mismatch. rnvp="
                    << frame.frameId
                    << " au=" << auHeader.frameId
                    << "\n";
                OutputDebugStringA(oss.str().c_str());
                ++logCount;
            }
            return false;
        }

        if (auHeader.magic == kH264AccessUnitPayloadMagicV2 ||
            auHeader.magic == kH264AccessUnitPayloadMagicV3) {
            const uint8_t* accessUnit =
                frame.data.data() + auHeader.headerBytes;
            const uint32_t calculatedCrc =
                ComputeCrc32(accessUnit, auHeader.accessUnitBytes);
            if (calculatedCrc != auHeader.accessUnitCrc32) {
                if (stats_) {
                    stats_->OnH264ReassemblerAuRejected("crc-mismatch");
                }
                static uint32_t logCount = 0;
                if (logCount < 16) {
                    std::ostringstream oss;
                    oss << "[FrameReassembler] Dropped H.264 AU: CRC mismatch. frameId="
                        << frame.frameId
                        << "\n";
                    OutputDebugStringA(oss.str().c_str());
                    ++logCount;
                }
                return false;
            }
        }

        return true;
    }

    bool FrameReassembler::StoreFecParity(
        PendingFrame& frame,
        const ParsedDataPacket& packet
    ) {
        if (!packet.isFec ||
            packet.payload == nullptr ||
            packet.payloadSize == 0 ||
            packet.fecParityPayloadBytes != packet.payloadSize) {
            return false;
        }

        const uint64_t maxFramePayloadBytes =
            static_cast<uint64_t>(frame.chunkCount) * kMaxUdpPayloadSize;
        if (packet.fecFramePayloadBytes == 0 ||
            packet.fecFramePayloadBytes > maxFramePayloadBytes ||
            packet.chunkIndex >= frame.chunkCount ||
            packet.fecProtectedChunkCount == 0 ||
            static_cast<uint32_t>(packet.chunkIndex) +
            packet.fecProtectedChunkCount > frame.chunkCount) {
            return false;
        }

        if(comparisonCommon_){
            if(frame.fecFramePayloadBytes&&frame.fecFramePayloadBytes!=packet.fecFramePayloadBytes)return false;
            for(const auto& g:frame.fecParityGroups)if(g.startChunkIndex==packet.chunkIndex)return false;
        }
        frame.fecFramePayloadBytes = packet.fecFramePayloadBytes;
        FecParityGroup group{};
        group.startChunkIndex = packet.chunkIndex;
        group.protectedChunkCount = packet.fecProtectedChunkCount;
        group.parityPayloadBytes = packet.fecParityPayloadBytes;
        group.parity.assign(
            packet.payload,
            packet.payload + packet.payloadSize
        );

        auto existing = std::find_if(
            frame.fecParityGroups.begin(),
            frame.fecParityGroups.end(),
            [&group](const FecParityGroup& candidate) {
                return candidate.startChunkIndex == group.startChunkIndex &&
                    candidate.protectedChunkCount == group.protectedChunkCount;
            }
        );

        if (existing != frame.fecParityGroups.end()) {
            *existing = std::move(group);
        }
        else {
            frame.fecParityGroups.push_back(std::move(group));
        }
        frame.latestSequence = packet.sequence;
        frame.lastUpdateTimeUs = packet.sendTimeUs;

        return true;
    }

    uint32_t FrameReassembler::TryRecoverMissingChunksWithFec(
        PendingFrame& frame
    ) {
        if (frame.fecFramePayloadBytes == 0 ||
            frame.fecParityGroups.empty()) {
            return 0;
        }

        uint32_t recoveredChunkCount = 0;

        for (const FecParityGroup& group : frame.fecParityGroups) {
            if (group.parity.empty() ||
                group.startChunkIndex >= frame.chunkCount ||
                group.protectedChunkCount == 0 ||
                static_cast<uint32_t>(group.startChunkIndex) +
                group.protectedChunkCount > frame.chunkCount) {
                continue;
            }

            uint16_t missingChunkIndex = 0;
            uint32_t missingInGroup = 0;

            const uint16_t groupEnd = static_cast<uint16_t>(
                group.startChunkIndex + group.protectedChunkCount
            );
            for (uint16_t chunkIndex = group.startChunkIndex;
                chunkIndex < groupEnd;
                ++chunkIndex) {
                if (!frame.received[chunkIndex]) {
                    missingChunkIndex = chunkIndex;
                    missingInGroup++;
                }
            }

            if (missingInGroup != 1) {
                continue;
            }

            const size_t recoveredChunkSize =
                ExpectedChunkSize(frame, missingChunkIndex);
            if (recoveredChunkSize == 0 ||
                recoveredChunkSize > group.parity.size()) {
                continue;
            }

            std::vector<uint8_t> recovered(
                group.parity.begin(),
                group.parity.begin() + recoveredChunkSize
            );

            for (uint16_t chunkIndex = group.startChunkIndex;
                chunkIndex < groupEnd;
                ++chunkIndex) {
                if (!frame.received[chunkIndex]) {
                    continue;
                }

                const std::vector<uint8_t>& chunk = frame.chunks[chunkIndex];
                const size_t xorSize =
                    (std::min)(recovered.size(), chunk.size());
                for (size_t i = 0; i < xorSize; ++i) {
                    recovered[i] ^= chunk[i];
                }
            }

            frame.chunks[missingChunkIndex] = std::move(recovered);
            frame.received[missingChunkIndex] = true;
            frame.receivedCount++;
            recoveredChunkCount++;
        }

        return recoveredChunkCount;
    }

    size_t FrameReassembler::ExpectedChunkSize(
        const PendingFrame& frame,
        uint16_t chunkIndex
    ) const {
        if (frame.fecFramePayloadBytes == 0 ||
            chunkIndex >= frame.chunkCount) {
            return 0;
        }

        const size_t offset =
            static_cast<size_t>(chunkIndex) * kMaxUdpPayloadSize;
        if (offset >= frame.fecFramePayloadBytes) {
            return 0;
        }

        return (std::min)(
            kMaxUdpPayloadSize,
            static_cast<size_t>(frame.fecFramePayloadBytes) - offset
        );
    }

    void FrameReassembler::CleanupOldFrames(uint64_t nowUs) {
        for (auto it = pendingFrames_.begin(); it != pendingFrames_.end();) {
            const auto& frame = it->second;

            if (nowUs > frame.lastUpdateTimeUs &&
                nowUs - frame.lastUpdateTimeUs > kFrameTimeoutUs) {

                // 未完成のままタイムアウトしたフレームはdrop扱い
                EmitFrameRecoveryOutcome(
                    frame,
                    "timeout-expired",
                    "expired",
                    frame.chunkCount - frame.receivedCount,
                    nowUs);
                if (stats_) {
                    stats_->OnDroppedFrame();
                }

                RetireFrame(
                    it->first,
                    frame,
                    RetiredFrameOutcome::Expired,
                    nowUs);
                it = pendingFrames_.erase(it);
            }
            else {
                ++it;
            }
        }
    }

    void FrameReassembler::RetireFrame(uint64_t frameKey) {
        recentlyCompletedFrames_.push_back(frameKey);
        recentlyCompletedFrameSet_.insert(frameKey);

        while (recentlyCompletedFrames_.size() > kCompletedFrameHistoryLimit) {
            const uint64_t oldFrameKey = recentlyCompletedFrames_.front();
            recentlyCompletedFrames_.pop_front();
            recentlyCompletedFrameSet_.erase(oldFrameKey);
        }
    }

    void FrameReassembler::RetireFrame(
        uint64_t frameKey,
        const PendingFrame& frame,
        RetiredFrameOutcome outcome,
        uint64_t eventTimeUs
    ) {
        if(comparisonCommon_){
            CommonRemember(frameKey,eventTimeUs);
            CommonRelease(frame,outcome==RetiredFrameOutcome::Completed?"completed":outcome==RetiredFrameOutcome::Expired?"expired":"rejected",eventTimeUs);
        }
        RetireFrame(frameKey);
        TrackRetiredFrame(frameKey, frame, outcome, eventTimeUs);
    }

    bool FrameReassembler::IsRecentlyCompletedFrame(uint64_t frameKey) const {
        return recentlyCompletedFrameSet_.find(frameKey) !=
            recentlyCompletedFrameSet_.end();
    }

    const FrameReassembler::RetiredFrameRecord*
        FrameReassembler::FindRetiredFrame(uint64_t frameKey) const {
        const auto found = retiredFrameIndex_.find(frameKey);
        if (found == retiredFrameIndex_.end() ||
            found->second >= retiredFrames_.size()) {
            return nullptr;
        }

        return &retiredFrames_[found->second];
    }

    void FrameReassembler::TrackRetiredFrame(
        uint64_t frameKey,
        const PendingFrame& frame,
        RetiredFrameOutcome outcome,
        uint64_t eventTimeUs
    ) {
        if (retiredFrameIndex_.find(frameKey) !=
            retiredFrameIndex_.end()) {
            return;
        }

        RetiredFrameRecord record{};
        record.frameKey = frameKey;
        record.frameId = frame.frameId;
        record.streamId = frame.streamId;
        record.codecType = frame.codecType;
        record.keyFrame = frame.keyFrame;
        record.largeFrame =
            frame.codecType == CodecType::H264 &&
            frame.chunkCount >= kH264LargeAuChunkThreshold;
        record.chunkCount = frame.chunkCount;
        record.receivedCount = frame.receivedCount;
        record.nackCount = frame.nackCount;
        record.lastNackMissingChunks = frame.lastNackMissingChunks;
        record.retransmitReceivedChunks =
            frame.retransmitReceivedChunks;
        record.retransmitDuplicatePackets =
            frame.retransmitDuplicatePackets;
        record.emergencyRepairReceivedChunks =
            frame.emergencyRepairReceivedChunks;
        record.emergencyRepairDuplicatePackets =
            frame.emergencyRepairDuplicatePackets;
        record.keyTinyLastChanceNackSent =
            frame.keyTinyLastChanceNackSent;
        record.keyTinyLastChanceMissingChunks =
            frame.keyTinyLastChanceMissingChunks;
        record.keyTinyLastChanceSlackUs =
            frame.keyTinyLastChanceSlackUs;
        record.sendTimeUs = frame.sendTimeUs;
        record.firstReceiveTimeUs = frame.firstReceiveTimeUs;
        record.recoveryExpireTimeUs = frame.recoveryExpireTimeUs;
        record.lastUpdateTimeUs = frame.lastUpdateTimeUs;
        record.recentArrivalIntervalUs = frame.recentArrivalIntervalUs;
        record.likelyArrivalSuppressionCount =
            frame.likelyArrivalSuppressionCount;
        const bool recentArrival =
            frame.lastUpdateTimeUs != 0 &&
            eventTimeUs >= frame.lastUpdateTimeUs &&
            eventTimeUs - frame.lastUpdateTimeUs <=
                kRecentArrivalWindowUs;
        const bool tightArrivalCadence =
            frame.recentArrivalIntervalUs > 0 &&
            frame.recentArrivalIntervalUs <= kRecentArrivalWindowUs;
        const bool hasFecParity = !frame.fecParityGroups.empty();
        const bool hasRecoverableFecParity =
            HasRecoverableFecParity(frame);
        record.likelyArrivalWindowHit =
            recentArrival ||
            tightArrivalCadence ||
            hasRecoverableFecParity;
        record.likelyArrivalRecentHit = recentArrival;
        record.likelyArrivalTightCadenceHit = tightArrivalCadence;
        record.likelyArrivalFecParityHit = hasFecParity;
        record.likelyArrivalFecRecoverableHit = hasRecoverableFecParity;
        record.eventTimeUs = eventTimeUs;
        record.outcome = outcome;

        retiredFrameIndex_[frameKey] = retiredFrames_.size();
        retiredFrames_.push_back(std::move(record));

        while (retiredFrames_.size() > kCompletedFrameHistoryLimit) {
            retiredFrameIndex_.erase(retiredFrames_.front().frameKey);
            retiredFrames_.pop_front();
            retiredFrameIndex_.clear();
            for (size_t i = 0; i < retiredFrames_.size(); ++i) {
                retiredFrameIndex_[retiredFrames_[i].frameKey] = i;
            }
        }
    }

    void FrameReassembler::EmitRetiredFrameRetransmitOutcome(
        const RetiredFrameRecord& retired,
        const ParsedDataPacket& packet,
        uint64_t receiveTimeUs
    ) const {
        if (stats_ == nullptr) {
            return;
        }

        const char* eventName = "retransmit-late-after-completed";
        const char* outcome = "completed";
        if (retired.outcome == RetiredFrameOutcome::Expired) {
            eventName = "retransmit-late-after-expired";
            outcome = "expired";
        }
        else if (retired.outcome == RetiredFrameOutcome::Rejected) {
            eventName = "retransmit-late-after-rejected";
            outcome = "rejected";
        }

        if (retired.outcome == RetiredFrameOutcome::Completed) {
            stats_->OnRetransmitLateAfterCompletedTiming(
                retired.largeFrame,
                packet.sendTimeUs,
                retired.eventTimeUs,
                receiveTimeUs);
        }

        const uint32_t missingChunks =
            retired.chunkCount > retired.receivedCount
            ? static_cast<uint32_t>(
                retired.chunkCount - retired.receivedCount)
            : 0;

        stats_->OnFrameRecoveryOutcome(
            eventName,
            outcome,
            retired.frameId,
            retired.streamId,
            retired.codecType,
            retired.keyFrame,
            retired.largeFrame,
            retired.chunkCount,
            retired.receivedCount,
            missingChunks,
            0,
            0,
            retired.nackCount,
            0,
            retired.lastNackMissingChunks,
            retired.retransmitReceivedChunks,
            retired.retransmitDuplicatePackets,
            retired.emergencyRepairReceivedChunks,
            retired.emergencyRepairDuplicatePackets,
            packet.sequence,
            packet.chunkIndex,
            packet.sequence,
            packet.chunkIndex,
            packet.sequence,
            packet.chunkIndex,
            true,
            packet.isEmergencyRepair,
            retired.recoveryExpireTimeUs,
            retired.lastUpdateTimeUs,
            retired.recentArrivalIntervalUs,
            retired.likelyArrivalSuppressionCount,
            retired.likelyArrivalWindowHit,
            retired.likelyArrivalRecentHit,
            retired.likelyArrivalTightCadenceHit,
            retired.likelyArrivalFecParityHit,
            retired.likelyArrivalFecRecoverableHit,
            retired.keyTinyLastChanceNackSent,
            retired.keyTinyLastChanceMissingChunks,
            retired.keyTinyLastChanceSlackUs,
            retired.sendTimeUs,
            retired.firstReceiveTimeUs != 0
                ? retired.firstReceiveTimeUs
                : retired.eventTimeUs,
            receiveTimeUs);
    }

    bool FrameReassembler::ShouldSuppressNackForFecGrace(
        const PendingFrame& frame,
        const FrameAckInfo& ackInfo,
        uint64_t nowUs,
        uint64_t minRecoverySlackUs
    ) const {
        if (frame.fecGraceSuppressionCount > 0 ||
            frame.recoveryExpireTimeUs == 0 ||
            nowUs >= frame.recoveryExpireTimeUs ||
            ackInfo.missingChunkCount == 0) {
            return false;
        }

        const bool h264Frame = frame.codecType == CodecType::H264;
        const bool largeH264Frame =
            h264Frame &&
            frame.chunkCount >= kH264LargeAuChunkThreshold;
        (void)largeH264Frame;
        if (h264Frame && frame.keyFrame) {
            const bool keySingletonFecCandidate =
                ackInfo.missingChunkCount == 1 &&
                HasRecoverableFecParity(frame);
            if (!keySingletonFecCandidate) {
                return false;
            }
        }

        const uint64_t requiredSlackUs =
            kNackFecGraceUs + minRecoverySlackUs;
        if (nowUs + requiredSlackUs >= frame.recoveryExpireTimeUs) {
            return false;
        }

        const bool hasRecoverableFecParity =
            HasRecoverableFecParity(frame);
        const bool smallLoss = h264Frame
            ? ackInfo.missingChunkCount <= 2
            : ackInfo.missingChunkCount == 1;
        return hasRecoverableFecParity || smallLoss;
    }

    bool FrameReassembler::ShouldDeferNackForLikelyArrival(
        const PendingFrame& frame,
        const FrameAckInfo& ackInfo,
        uint64_t nowUs,
        uint64_t minRecoverySlackUs
    ) const {
        if (frame.likelyArrivalSuppressionCount > 1 ||
            frame.recoveryExpireTimeUs == 0 ||
            nowUs >= frame.recoveryExpireTimeUs ||
            ackInfo.missingChunkCount == 0 ||
            frame.keyFrame) {
            return false;
        }

        const bool h264Frame = frame.codecType == CodecType::H264;
        const uint64_t requiredSlackUs =
            kNackLikelyArrivalGraceUs + minRecoverySlackUs;
        if (nowUs + requiredSlackUs >= frame.recoveryExpireTimeUs) {
            return false;
        }

        const bool smallLoss = h264Frame
            ? ackInfo.missingChunkCount <= 2
            : ackInfo.missingChunkCount == 1;
        if (!smallLoss) {
            return false;
        }

        const bool recentArrival =
            frame.lastUpdateTimeUs != 0 &&
            nowUs >= frame.lastUpdateTimeUs &&
            nowUs - frame.lastUpdateTimeUs <= kRecentArrivalWindowUs;
        const bool tightArrivalCadence =
            frame.recentArrivalIntervalUs > 0 &&
            frame.recentArrivalIntervalUs <= kRecentArrivalWindowUs;
        const bool hasRecoverableFecParity =
            HasRecoverableFecParity(frame);

        return recentArrival || tightArrivalCadence ||
            hasRecoverableFecParity;
    }

    bool FrameReassembler::HasRecoverableFecParity(
        const PendingFrame& frame
    ) const {
        if (frame.fecFramePayloadBytes == 0 ||
            frame.fecParityGroups.empty() ||
            frame.chunkCount == 0) {
            return false;
        }

        for (const FecParityGroup& group : frame.fecParityGroups) {
            if (group.parity.empty() ||
                group.startChunkIndex >= frame.chunkCount ||
                group.protectedChunkCount == 0 ||
                static_cast<uint32_t>(group.startChunkIndex) +
                    group.protectedChunkCount > frame.chunkCount) {
                continue;
            }

            uint16_t missingChunkIndex = 0;
            uint32_t missingInGroup = 0;

            const uint16_t groupEnd = static_cast<uint16_t>(
                group.startChunkIndex + group.protectedChunkCount
            );
            for (uint16_t chunkIndex = group.startChunkIndex;
                chunkIndex < groupEnd;
                ++chunkIndex) {
                if (!frame.received[chunkIndex]) {
                    missingChunkIndex = chunkIndex;
                    missingInGroup++;
                }
            }

            if (missingInGroup != 1) {
                continue;
            }

            const size_t recoveredChunkSize =
                ExpectedChunkSize(frame, missingChunkIndex);
            if (recoveredChunkSize > 0 &&
                recoveredChunkSize <= group.parity.size()) {
                return true;
            }
        }

        return false;
    }

    uint32_t FrameReassembler::CalculateNackRequestedChunkBudget(
        const PendingFrame& frame,
        uint64_t nowUs,
        uint64_t minRecoverySlackUs
    ) const {
        if (frame.recoveryExpireTimeUs == 0 ||
            nowUs >= frame.recoveryExpireTimeUs) {
            return 0;
        }

        uint64_t slackUs = frame.recoveryExpireTimeUs - nowUs;
        if (slackUs <= minRecoverySlackUs) {
            return 0;
        }
        slackUs -= minRecoverySlackUs;
        const uint32_t budget =
            static_cast<uint32_t>(slackUs / kRepairChunkBudgetUs);
        return std::clamp<uint32_t>(budget, 1, 64);
    }

    bool FrameReassembler::ShouldSkipNackAsTooLate(
        const PendingFrame& frame,
        const FrameAckInfo& ackInfo,
        uint64_t nowUs,
        uint64_t minRecoverySlackUs,
        uint32_t requestedChunkBudget
    ) const {
        if (frame.recoveryExpireTimeUs == 0 ||
            nowUs >= frame.recoveryExpireTimeUs ||
            frame.keyFrame ||
            ackInfo.missingChunkCount <= requestedChunkBudget) {
            return false;
        }

        const uint64_t slackUs = frame.recoveryExpireTimeUs - nowUs;
        if (slackUs > kTooLateDecisionWindowUs + minRecoverySlackUs) {
            return false;
        }

        const bool h264Frame = frame.codecType == CodecType::H264;
        const bool largeH264Frame =
            h264Frame &&
            frame.chunkCount >= kH264LargeAuChunkThreshold;
        if (largeH264Frame && frame.nackCount == 0) {
            return false;
        }

        return ackInfo.missingChunkCount >=
            (std::max<uint32_t>)(3, requestedChunkBudget + 2);
    }

    void FrameReassembler::UpdateFrameArrivalTiming(
        PendingFrame& frame,
        uint64_t receiveTimeUs
    ) const {
        if (frame.lastUpdateTimeUs != 0 &&
            receiveTimeUs >= frame.lastUpdateTimeUs) {
            frame.previousUpdateTimeUs = frame.lastUpdateTimeUs;
            frame.recentArrivalIntervalUs =
                receiveTimeUs - frame.lastUpdateTimeUs;
        }
        frame.lastUpdateTimeUs = receiveTimeUs;
    }

    uint64_t FrameReassembler::MakeFrameKey(
        uint32_t streamId,
        uint32_t frameId
    ) const {
        return (static_cast<uint64_t>(streamId) << 32) |
            static_cast<uint64_t>(frameId);
    }

    FrameAckInfo FrameReassembler::BuildAckInfoFromPendingFrame(
        const PendingFrame& frame
    ) const {
        FrameAckInfo ack{};
        ack.valid = true;
        ack.firstReceiveUs=frame.firstReceiveTimeUs;ack.sendUs=frame.sendTimeUs;
        ack.recoveryDeadlineUs=frame.recoveryExpireTimeUs;

        ack.frameId = frame.frameId;
        ack.streamId = frame.streamId;

        ack.latestSequence = frame.latestSequence;

        ack.receivedChunkCount = frame.receivedCount;
        ack.chunkCount = frame.chunkCount;
        ack.codecType = frame.codecType;
        ack.keyFrame = frame.keyFrame;
        ack.largeFrame =
            frame.codecType == CodecType::H264 &&
            frame.chunkCount >= kH264LargeAuChunkThreshold;

        uint32_t totalMissingChunks = 0;

        for (uint16_t chunkIndex = 0; chunkIndex < frame.chunkCount; ++chunkIndex) {
            if (!frame.received[chunkIndex]) {
                totalMissingChunks++;

                if (ack.missingChunkIndices.size() < kMaxAckMissingChunkIndices) {
                    ack.missingChunkIndices.push_back(chunkIndex);
                }
            }
        }

        ack.missingChunkCount = totalMissingChunks;

        return ack;
    }

    void FrameReassembler::EmitFrameRecoveryOutcome(
        const PendingFrame& frame,
        const char* eventName,
        const char* outcome,
        uint32_t missingChunks,
        uint64_t eventTimeUs,
        uint32_t packetSequence,
        uint16_t packetChunkIndex,
        bool packetWasRetransmit,
        bool packetWasEmergencyRepair
    ) const {
        if (stats_ == nullptr || frame.chunkCount == 0) {
            return;
        }

        if(observer_)observer_(BuildAckInfoFromPendingFrame(frame),eventName,outcome,eventTimeUs);

        const bool recentArrival =
            frame.lastUpdateTimeUs != 0 &&
            eventTimeUs >= frame.lastUpdateTimeUs &&
            eventTimeUs - frame.lastUpdateTimeUs <=
                kRecentArrivalWindowUs;
        const bool tightArrivalCadence =
            frame.recentArrivalIntervalUs > 0 &&
            frame.recentArrivalIntervalUs <= kRecentArrivalWindowUs;
        const bool hasFecParity = !frame.fecParityGroups.empty();
        const bool hasRecoverableFecParity =
            HasRecoverableFecParity(frame);
        const bool likelyArrivalWindowHit =
            recentArrival ||
            tightArrivalCadence ||
            hasRecoverableFecParity;

        stats_->OnFrameRecoveryOutcome(
            eventName,
            outcome,
            frame.frameId,
            frame.streamId,
            frame.codecType,
            frame.keyFrame,
            frame.codecType == CodecType::H264 &&
                frame.chunkCount >= kH264LargeAuChunkThreshold,
            frame.chunkCount,
            frame.receivedCount,
            missingChunks,
            frame.fecParityPackets,
            frame.fecRecoveredChunks,
            frame.nackCount,
            frame.postNackReceivedChunks,
            frame.nackRequestedChunks,
            frame.retransmitReceivedChunks,
            frame.retransmitDuplicatePackets,
            frame.emergencyRepairReceivedChunks,
            frame.emergencyRepairDuplicatePackets,
            frame.lastPacketSequence,
            frame.lastPacketChunkIndex,
            frame.lastRetransmitSequence,
            frame.lastRetransmitChunkIndex,
            packetSequence,
            packetChunkIndex,
            packetWasRetransmit,
            packetWasEmergencyRepair,
            frame.recoveryExpireTimeUs,
            frame.lastUpdateTimeUs,
            frame.recentArrivalIntervalUs,
            frame.likelyArrivalSuppressionCount,
            likelyArrivalWindowHit,
            recentArrival,
            tightArrivalCadence,
            hasFecParity,
            hasRecoverableFecParity,
            frame.keyTinyLastChanceNackSent,
            frame.keyTinyLastChanceMissingChunks,
            frame.keyTinyLastChanceSlackUs,
            frame.sendTimeUs,
            frame.firstReceiveTimeUs,
            eventTimeUs);
    }

    void FrameReassembler::TrackRnvpSequence(const ParsedDataPacket& packet) {
        if (!packet.isRnvp) {
            return;
        }

        if (!hasLastRnvpSequence_) {
            hasLastRnvpSequence_ = true;
            lastRnvpSequence_ = packet.sequence;
            return;
        }

        // 古いsequence、または同じsequenceが後から来た場合
        // UDPの順序入れ替え、または重複受信として観測する
        if (packet.sequence <= lastRnvpSequence_) {
            if (stats_) {
                stats_->OnReorderedPacket();
                if (pendingMissingRnvpSequences_.erase(packet.sequence) > 0) {
                    stats_->OnMissingPacketsRecovered(1);
                }
            }

            return;
        }

        // sequenceが飛んだ場合、その間の番号を欠番として数える
        //
        // 例：
        // last = 10
        // current = 14
        // missing = 14 - 10 - 1 = 3
        // 欠番: 11, 12, 13
        const uint32_t expectedNext = lastRnvpSequence_ + 1;

        if (packet.sequence > expectedNext) {
            const uint32_t gapCount = packet.sequence - expectedNext;

            if (gapCount <= kMaxTrackedRnvpSequenceGap) {
                uint64_t newlyMissing = 0;
                for (uint32_t sequence = expectedNext;
                    sequence < packet.sequence;
                    ++sequence) {
                    if (pendingMissingRnvpSequences_.insert(sequence).second) {
                        newlyMissing++;
                    }
                }

                if (stats_) {
                    stats_->OnMissingPackets(newlyMissing);
                }
            }
            else {
                pendingMissingRnvpSequences_.clear();
            }
        }

        lastRnvpSequence_ = packet.sequence;
    }

} // namespace net

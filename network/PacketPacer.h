#pragma once

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace net {

    enum class PacketPacingPriority {
        Normal,
        High,
        Critical,
        Emergency
    };

    struct PacketPacerStats {
        bool highResolutionTimerAvailable=false;
        uint64_t waitFailures=0,dispatchRejectedPackets=0;
        bool enabled = false;
        uint32_t targetBitrateBps = 0;
        uint32_t repairTargetBitrateBps = 0;
        uint32_t queuedPackets = 0;
        uint32_t highPriorityQueuedPackets = 0;
        uint32_t normalQueuedPackets = 0;
        uint64_t queuedPayloadBytes = 0; // Live UDP payload backlog, not historical residence time.
        uint64_t enqueuedPackets = 0;
        uint64_t sentPackets = 0;
        uint64_t sentBytes = 0;
        uint64_t repairSentPackets = 0;
        uint64_t repairSentBytes = 0;
        uint64_t repairBorrowedPackets = 0;
        uint64_t repairBorrowedBytes = 0;
        uint64_t emergencySentPackets = 0;
        uint64_t emergencySentBytes = 0;
        uint64_t emergencyBorrowedPackets = 0;
        uint64_t emergencyBorrowedBytes = 0;
        double emergencyLastQueueAgeMs = 0.0;
        double emergencyMaxQueueAgeMs = 0.0;
        double emergencyAvgQueueAgeMs = 0.0;
        uint64_t droppedPackets = 0;
        uint64_t deadlineDroppedPackets = 0;
        uint64_t highPriorityDeadlineDroppedPackets = 0;
        uint64_t normalDeadlineDroppedPackets = 0;
        uint64_t overflowDroppedPackets = 0;
        double currentQueueDelayMs = 0.0;
        double maxQueueDelayMs = 0.0;
        double videoCreditBytes = 0.0;
        double repairCreditBytes = 0.0;
    };

    class PacketPacer {
    public:
        struct Event {const char* kind;uint64_t nowUs,startUs,dueUs,enqueueUs;uint32_t frameId,sequence;size_t ipBytes;uint32_t queued;uint32_t rateBps=0;
            uint32_t streamId=0;uint16_t chunkIndex=0;uint8_t packetType=0;uint64_t enqueueOrder=0;};
        using Observer=std::function<void(const Event&)>;
        using SendResultCallback=std::function<bool(std::vector<uint8_t>&&,const char*)>;
        using SendCallback =
            std::function<void(std::vector<uint8_t>&&, const char*)>;
        using DropCallback =
            std::function<bool(const std::vector<uint8_t>&, const char*)>;

        PacketPacer();
        ~PacketPacer();

        void Start(SendCallback callback);
        void StartWithResult(SendResultCallback callback);
        void SetObserver(Observer observer){std::lock_guard lock(mutex_);observer_=std::move(observer);}
        void SetOutcomeObserver(Observer observer){std::lock_guard lock(mutex_);outcomeObserver_=std::move(observer);}
        void SetDropCallback(DropCallback callback);
        void Stop();

        void SetEnabled(bool enabled);
        bool IsEnabled() const;

        void SetTargetBitrateBps(uint32_t bitrateBps);
        uint32_t GetTargetBitrateBps() const;
        // Independent experiment: no accumulated burst, all queued priorities.
        // IPv4+UDP overhead included; zero preserves legacy credit pacing.
        void SetPacketSpacingRateBps(uint32_t rateBps);
        void SetFifoOrder(bool enabled){std::lock_guard lock(mutex_);fifoOrder_=enabled;}

        bool EnqueuePacket(
            std::vector<uint8_t>&& packet,
            const char* context,
            PacketPacingPriority priority,
            uint64_t deadlineUs
        );

        PacketPacerStats GetStats() const;
        void ResetStats();

    private:
        struct QueuedPacket {
            std::vector<uint8_t> data;
            std::string context;
            uint64_t enqueueTimeUs = 0;
            uint64_t enqueueOrder=0;
            uint64_t deadlineUs = 0;
            PacketPacingPriority priority = PacketPacingPriority::Normal;
            bool hasRnvpDataSequence = false;
            uint32_t rnvpDataSequence = 0;
        };

        void SendLoop();
        uint64_t NowMicroseconds() const;
        void RefillPacingCreditLocked(uint64_t nowUs);
        uint64_t CalculateVideoCreditWaitUsLocked(size_t packetBytes) const;
        uint64_t CalculateRepairCreditWaitUsLocked(size_t packetBytes) const;
        void FillRnvpDataSequence(QueuedPacket& packet) const;
        bool SelectNextPacketLocked(bool& useHighPriority) const;
        bool HasCreditForPacketLocked(
            const QueuedPacket& packet,
            bool highPriority
        ) const;
        void InsertQueuedPacketLocked(
            QueuedPacket&& packet,
            PacketPacingPriority priority
        );
        uint32_t QueueSizeLocked() const;
        void DropOneForOverflowLocked(PacketPacingPriority incomingPriority);
        void DropExpiredFrontPacketsLocked(uint64_t nowUs);
        uint32_t GetRepairTargetBitrateBpsLocked() const;
        void EmitLocked(const char* kind,const QueuedPacket* packet,uint64_t start,uint64_t due);
        void OutcomeLocked(const char* kind,const QueuedPacket& packet);
        void CancelQueuesLocked(const char* reason);
        void WaitLocked(std::unique_lock<std::mutex>& lock,uint64_t due,void* timer);

    private:
        mutable std::mutex mutex_;
        std::condition_variable cv_;

        std::deque<QueuedPacket> highPriorityQueue_;
        std::deque<QueuedPacket> normalQueue_;

        SendResultCallback sendCallback_;
        Observer observer_;
        Observer outcomeObserver_;
        void* stopEvent_=nullptr;
        DropCallback dropCallback_;
        std::thread workerThread_;
        bool running_ = false;

        std::atomic<bool> enabled_{ true };
        std::atomic<uint32_t> targetBitrateBps_{ 6000000 };

        PacketPacerStats stats_{};

        uint64_t nextSendTimeUs_ = 0;
        uint32_t packetSpacingRateBps_ = 0;
        bool fifoOrder_=false;uint64_t lastSentCompletedUs_=0,lastSentIpBytes_=0,enqueueOrder_=0;
        uint64_t lastCreditUpdateUs_ = 0;
        double pacingCreditBytes_ = 0.0;
        double repairCreditBytes_ = 0.0;

        static constexpr uint32_t kMinBitrateBps = 100000;
        static constexpr uint32_t kMaxQueuedPackets = 512;
        static constexpr double kMaxBurstWindowSec = 0.020;
        static constexpr double kInitialBurstWindowSec = 0.005;
    };

} // namespace net

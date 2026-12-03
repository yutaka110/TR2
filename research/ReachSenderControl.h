#pragma once
#include <algorithm>
#include <cstdint>
#include <map>
#include <deque>
namespace reach {
// Per-session successful send history. A missing report is only a provisional
// observation; 40 ms of sender time allows an already-in-flight receipt to win.
class SentFeedbackHistory {
    struct Record {uint64_t sent=0,pending=0;int outcome=0;};
    std::map<uint32_t,Record> records_;
    std::deque<std::pair<uint32_t,uint64_t>> order_;
    uint32_t stream_=0;
public:
    static constexpr uint64_t LifetimeUs=2000000,WaitUs=40000;
    static constexpr size_t Capacity=4096;
    void Reset(uint32_t stream){stream_=stream;records_.clear();order_.clear();}
    void Prune(uint64_t now){while(!order_.empty()&&(records_.size()>Capacity||(now>=order_.front().second&&now-order_.front().second>=LifetimeUs))){
        records_.erase(order_.front().first);order_.pop_front();}}
    void Sent(uint32_t stream,uint32_t seq,uint64_t now){
        if(stream!=stream_)Reset(stream);Prune(now);
        // A sequence collision within the retention window cannot be disambiguated.
        if(records_.count(seq)){records_[seq].outcome=3;return;}
        records_[seq]={now,0,0};order_.push_back({seq,now});Prune(now);
    }
    struct Result {const char* reason;uint64_t sent=0,pending=0;int sample=-1;};
    Result Observe(uint32_t stream,uint32_t seq,uint64_t now,unsigned flags){
        Prune(now);if(stream!=stream_)return {"wrong_stream"};
        auto it=records_.find(seq);if(it==records_.end())return {"no_send_history"};
        auto& r=it->second;
        if(now<r.sent)return {"before_send",r.sent};
        if((flags&3)!=1&&(flags&3)!=2)return {"invalid_flags",r.sent,r.pending};
        if(r.outcome==3)return {"ambiguous_sequence",r.sent,r.pending};
        if(flags&1){
            if(r.outcome==1)return {"duplicate_received",r.sent,r.pending};
            if(r.outcome==2){r.outcome=1;return {"late_received_after_sample",r.sent,r.pending};}
            const auto pending=r.pending;r.outcome=1;r.pending=0;
            return {pending?"reordered_received":"received",r.sent,pending,0};
        }
        if(r.outcome)return {"missing_after_outcome",r.sent,r.pending};
        if(r.pending)return {"duplicate_missing",r.sent,r.pending};
        r.pending=now;return {"pending_missing",r.sent,r.pending};
    }
    template<class F> void Expire(uint64_t now,F emit){Prune(now);for(auto& [seq,r]:records_)
        if(!r.outcome&&r.pending&&now>=r.pending&&now-r.pending>=WaitUs){r.outcome=2;emit(seq,Result{"missing_after_wait",r.sent,r.pending,1});}}
    size_t Size()const{return records_.size();}
};

struct TransitionAdmission {bool allowed=false;uint64_t estimateUs=0;const char* reason="no_partial_frame";};
inline TransitionAdmission AdmitTransition(uint64_t now,uint64_t remainingIp,uint64_t queueIp,
    uint64_t oldDeadline,uint64_t idrDeadline,uint64_t idrIp,bool materialized){
    // Use the minimum permitted future rate, IP overhead, one outstanding packet
    // interval and 2 ms dispatch margin. This is a bound on pacing work, not OS time.
    TransitionAdmission a;
    if(!materialized){a.reason="idr_unavailable";return a;}
    if(!remainingIp)return a;
    a.estimateUs=(std::max(remainingIp,queueIp)+1280)*8+2000;
    if(oldDeadline<=now||a.estimateUs>=std::min<uint64_t>(40000,oldDeadline-now)){a.reason="prefix_will_not_fit";return a;}
    if(idrDeadline<=now||a.estimateUs+20000+idrIp*8>=idrDeadline-now){a.reason="idr_deadline_margin";return a;}
    a.allowed=true;a.reason="partial_prefix_fits";return a;
}
// Explicit development heuristic, not a capacity estimate. Inputs are local
// queue bytes and deduplicated, already received transport feedback only.
class SenderCongestion {
    uint32_t maximum_,rate_;uint64_t lastUpdate_=0,lastIncrease_=0,lastFeedback_=0;
    bool floorRecheck_=false;uint64_t lastPressure_=0,lastRateChange_=0;
    uint64_t received_=0,missing_=0;
public:
    explicit SenderCongestion(uint32_t maximum,bool floorRecheck=false):maximum_(maximum),rate_(maximum),floorRecheck_(floorRecheck){}
    void Observe(uint64_t now,bool missing){lastFeedback_=now;++received_;missing_+=missing;}
    void Touch(uint64_t now){lastFeedback_=now;}
    void Sample(bool missing){++received_;missing_+=missing;}
    struct Step {bool updated=false,initialized=false;uint32_t before=0,after=0,encoder=0;uint64_t samples=0,missing=0,lastFeedback=0,queueUs=0;const char* reason="hold";
        uint64_t lastPressure=0,lastRateChange=0,reviewBefore=0,reviewAfter=0;bool loss=false,silence=false,floorQueueOnly=false,preservedReview=false;};
    Step Update(uint64_t now,uint64_t queuedBytes){
        Step s;s.before=s.after=rate_;s.encoder=EncoderRate();
        if(!lastUpdate_){lastUpdate_=lastIncrease_=now;s.initialized=true;s.reviewAfter=now+1000000;return s;}
        if(now<lastUpdate_||now-lastUpdate_<200000)return s;
        s.updated=true;s.samples=received_;s.missing=missing_;s.lastFeedback=lastFeedback_;
        s.queueUs=queuedBytes*8000000ull/rate_;
        const bool silence=!lastFeedback_?now-lastIncrease_>=500000:now>=lastFeedback_&&now-lastFeedback_>=500000;
        s.reviewBefore=lastIncrease_+1000000;s.loss=received_>=8&&missing_*20>=received_;s.silence=silence;
        s.floorQueueOnly=rate_==1000000&&s.queueUs>=60000&&!silence&&!s.loss;
        if(s.queueUs>=60000||silence||s.loss){
            rate_=std::max<uint32_t>(1000000,rate_*4/5);
            s.reason=s.queueUs>=60000?"local_backlog":silence?"feedback_silence":"reported_loss";
            lastPressure_=now;
            // The pressure observation remains current. Only queue-only pressure
            // at the floor preserves the earliest review time; loss and silence
            // still restart cooldown. All fresh/low-queue increase gates remain.
            s.preservedReview=floorRecheck_&&s.floorQueueOnly;
            if(!s.preservedReview)lastIncrease_=now;
        }else if(received_>=8&&missing_*50<received_&&s.queueUs<20000&&now-lastIncrease_>=1000000){
            rate_=std::min(maximum_,rate_+100000);s.reason="cautious_increase";lastIncrease_=now;
        }
        if(rate_!=s.before)lastRateChange_=now;
        s.lastPressure=lastPressure_;s.lastRateChange=lastRateChange_;s.reviewAfter=lastIncrease_+1000000;
        received_=missing_=0;lastUpdate_=now;s.after=rate_;s.encoder=EncoderRate();return s;
    }
    uint32_t EncoderRate()const{return std::min<uint32_t>(1500000,rate_*55/100);}
};
inline bool AllowTransitionPacket(bool enabled,uint64_t now,uint64_t capture,uint64_t generation,
    uint64_t active,uint64_t until,uint64_t committed,bool offered,bool repair){
    return enabled&&offered&&!repair&&generation+1==active&&committed<active&&now<until&&now>=capture&&now-capture<200000;
}
}

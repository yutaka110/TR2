#define NOMINMAX
#include "ReachBudgetTransport.h"
#include "ReachFoundation.h"
#include "ReachJson.h"
namespace reach {
namespace {std::string Hex(std::span<const uint8_t> data){std::string s;for(auto b:data){s+="0123456789abcdef"[b>>4];s+="0123456789abcdef"[b&15];}return s;}}
BudgetTransport::BudgetTransport(const IpBudgetConfig& c,const std::filesystem::path& dir,uint64_t duration):budget_(c),config_(c),directory_(dir),duration_(duration){
    log_.open(dir/"ip_budget.csv");feedback_.open(dir/"feedback_rx.csv");log_.exceptions(std::ios::badbit|std::ios::failbit);feedback_.exceptions(std::ios::badbit|std::ios::failbit);
    log_<<"event_id,event_us,direction,kind,status,payload_bytes,ip_bytes,attempted_ip_bytes,discarded_before_send_bytes,total_used_ip_bytes,direction_used_ip_bytes,wire_hex\n";
    feedback_<<"received_us,kind,wire_hex\n";
    timing_.open(dir/"budget_timing.csv");timing_.exceptions(std::ios::badbit|std::ios::failbit);
    timing_<<"event_id,start_us,lock_wait_us,send_us,journal_us\n";
    deadlines_.open(dir/"deadline_admission.csv");deadlines_.exceptions(std::ios::badbit|std::ios::failbit);
    deadlines_<<"start_us,check_us,pre_send_us,return_us,deadline_us,direction,kind,frame_id,packet_sequence,status,ip_bytes\n";
}
BudgetTransport::~BudgetTransport(){try{Finish();}catch(...){}}
void BudgetTransport::Start(uint64_t origin){std::lock_guard lock(mutex_);if(origin_)throw std::runtime_error("budget already started");origin_=origin;}
int BudgetTransport::Send(bool up,SOCKET socket,std::span<const uint8_t> bytes,const sockaddr_in& destination,uint64_t deadlineUs){
    const auto started=MonotonicUs();std::lock_guard lock(mutex_);
    const std::string direction=up?"uplink":"downlink",kind=IpPacketClass(bytes);const auto ip=bytes.size()+28;
    auto [countIt,created]=counts_.try_emplace(direction+"/"+kind);auto& count=countIt->second;
    net::RnvpHeaderV1 header{};net::DecodeRnvpHeaderV1(bytes.data(),bytes.size(),header);
    const auto now=MonotonicUs();const auto relative=origin_?now-origin_:0;
    auto recordDeadline=[&](const char* status,uint64_t preSend,uint64_t returned){if(deadlineUs)
        deadlines_<<started<<','<<now<<','<<preSend<<','<<returned<<','<<deadlineUs<<','<<direction<<','<<kind<<','<<header.frameId<<','<<header.sequence<<','<<status<<','<<ip<<'\n';};
    // After classification and lock acquisition: no debit, IP offer, or send.
    if(deadlineUs&&now>=deadlineUs){if(created)counts_.erase(countIt);recordDeadline("admission_expired",0,MonotonicUs());return ExpiredBeforeAdmission;}
    auto proposed=budget_; // stage admission; a last-moment expiry must not debit
    std::string status;
    if(!origin_||closed_||relative>=duration_)status="trial_closed";
    else if(kind=="unknown"){status="unknown_protocol";error_="unclassified budget packet";}
    else status=proposed.Admit(relative,up,ip);
    int result=0;const bool attempt=status=="allowed";const auto beforeSend=MonotonicUs();
    if(attempt&&deadlineUs&&beforeSend>=deadlineUs){if(created)counts_.erase(countIt);recordDeadline("pre_send_expired",beforeSend,MonotonicUs());return ExpiredBeforeAdmission;}
    budget_=proposed;count.offered+=ip;
    if(attempt){
        count.attempted+=ip;
        result=sendto(socket,reinterpret_cast<const char*>(bytes.data()),static_cast<int>(bytes.size()),0,reinterpret_cast<const sockaddr*>(&destination),sizeof(destination));
        if(result==static_cast<int>(bytes.size())){count.sent+=ip;status="sent";}
        else{count.errors+=ip;status="send_error";error_="budgeted sendto failed";}
    }else count.rejected+=ip;
    const auto afterSend=MonotonicUs();recordDeadline(status.c_str(),beforeSend,afterSend);log_<<++sequence_<<','<<relative<<','<<direction<<','<<kind<<','<<status<<','<<bytes.size()<<','<<ip<<','<<(attempt?ip:0)<<','<<(attempt?0:ip)<<','<<budget_.Used(0)<<','<<budget_.Used(up?1:2)<<','<<Hex(bytes)<<'\n';
    const auto afterLog=MonotonicUs();if(afterLog-started>2000)timing_<<sequence_<<','<<started<<','<<now-started<<','<<afterSend-beforeSend<<','<<afterLog-afterSend<<'\n';
    return result;
}
void BudgetTransport::Feedback(std::span<const uint8_t> bytes){std::lock_guard lock(mutex_);++received_;feedback_<<MonotonicUs()<<','<<IpPacketClass(bytes)<<','<<Hex(bytes)<<'\n';}
uint64_t BudgetTransport::Received(){std::lock_guard lock(mutex_);return received_;}
uint64_t BudgetTransport::RemainingUplinkBytes(){std::lock_guard lock(mutex_);if(!origin_||closed_)return 0;
    return std::min(config_.total.maxBytes-budget_.Used(0),config_.up.maxBytes-budget_.Used(1));}
void BudgetTransport::CloseAdmission(){std::lock_guard lock(mutex_);closed_=true;}
void BudgetTransport::Check(){std::lock_guard lock(mutex_);if(!error_.empty())throw std::runtime_error(error_);}
void BudgetTransport::Finish(){
    std::lock_guard lock(mutex_);if(finished_)return;closed_=true;
    std::ofstream out(directory_/"ip_budget_summary.json");out.exceptions(std::ios::badbit|std::ios::failbit);
    out<<"{\"origin_us\":"<<origin_<<",\"duration_us\":"<<duration_<<",\"attempted_ip_bytes\":"<<budget_.Used(0)<<",\"uplink_ip_bytes\":"<<budget_.Used(1)<<",\"downlink_ip_bytes\":"<<budget_.Used(2)<<",\"feedback_received\":"<<received_<<",\"error\":"<<JsonString(error_)<<",\"classes\":{";
    bool first=true;for(const auto& [name,c]:counts_){if(!first)out<<',';first=false;out<<JsonString(name)<<":{\"offered_ip_bytes\":"<<c.offered<<",\"attempted_ip_bytes\":"<<c.attempted<<",\"sent_ip_bytes\":"<<c.sent<<",\"discarded_before_send_bytes\":"<<c.rejected<<",\"send_error_ip_bytes\":"<<c.errors<<'}';}
    out<<"}}\n";out.close();log_.close();feedback_.close();timing_.close();deadlines_.close();finished_=true;
}
}

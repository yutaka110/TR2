#define HOLD_PACING_ENTRY hold_pacing_regression
#include "test_reach_hold_pacing.cpp"
#undef HOLD_PACING_ENTRY
#include "../research/ReachBudgetTransport.h"
#include "../research/ReachFoundation.h"
#include "../research/ReachJson.h"
#include <condition_variable>
#include <numeric>
#ifndef PACER_DEADLINE_ENTRY
#define PACER_DEADLINE_ENTRY main
#endif
int PACER_DEADLINE_ENTRY(int argc,char** argv){try{
    check(argc==2,"output directory required");check(hold_pacing_regression()==0,"hold regression");
    const std::filesystem::path out=argv[1];std::filesystem::create_directories(out);
    std::vector<uint64_t> coarse;
    {std::mutex m;std::condition_variable cv;std::unique_lock l(m);
     for(int i=0;i<32;++i){auto t=clockUs();cv.wait_for(l,std::chrono::microseconds(2908));coarse.push_back(clockUs()-t);}}
    std::vector<PacketPacer::Event> events;std::vector<uint64_t> sent;std::mutex m;
    {PacketPacer p;p.SetTargetBitrateBps(100000000);p.SetPacketSpacingRateBps(3500000);
     p.SetObserver([&](const PacketPacer::Event& e){events.push_back(e);});
     p.Start([&](std::vector<uint8_t>&&,const char*){std::lock_guard l(m);sent.push_back(clockUs());});
     for(int i=0;i<48;++i)p.EnqueuePacket(std::vector<uint8_t>(1244),"precision",PacketPacingPriority::Normal,clockUs()+3000000);
     auto end=clockUs()+4000000;while(clockUs()<end){bool done;{std::lock_guard l(m);done=sent.size()==48;}if(done)break;std::this_thread::sleep_for(std::chrono::milliseconds(1));}
     p.Stop();check(sent.size()==48,"precision probe stalled");check(p.GetStats().highResolutionTimerAvailable&&p.GetStats().waitFailures==0,"high-resolution timer unavailable/failure");}
    std::vector<uint64_t> gaps;for(size_t i=1;i<sent.size();++i){gaps.push_back(sent[i]-sent[i-1]);check(gaps.back()>=2908,"minimum spacing violated");}
    auto sorted=gaps;std::sort(sorted.begin(),sorted.end());check(sorted[sorted.size()/2]<10000,"precision median still >=10ms");
    std::ofstream timing(out/"wait_probe.csv");timing<<"kind,elapsed_us\n";for(auto v:coarse)timing<<"legacy_condition_variable,"<<v<<'\n';for(auto v:gaps)timing<<"new_dispatch_gap,"<<v<<'\n';
    for(const auto& e:events)if(std::string(e.kind)=="precise_wait")timing<<"new_wake_lateness,"<<(e.nowUs>e.dueUs?e.nowUs-e.dueUs:0)<<'\n';timing.close();
    {PacketPacer p;std::atomic<unsigned> calls=0;p.SetTargetBitrateBps(100000000);p.SetPacketSpacingRateBps(100000);
     p.StartWithResult([&](std::vector<uint8_t>&&,const char*){return ++calls>10;});
     const auto start=clockUs();for(int i=0;i<11;++i)p.EnqueuePacket(std::vector<uint8_t>(1244),"reject",PacketPacingPriority::Emergency,clockUs()+2000000);
     while(calls<11&&clockUs()-start<500000)std::this_thread::sleep_for(std::chrono::milliseconds(1));p.Stop();
     check(calls==11&&clockUs()-start<500000,"unsent rejections consumed packet intervals");check(p.GetStats().dispatchRejectedPackets==10&&p.GetStats().sentPackets==1,"dispatch result accounting");}
    {PacketPacer p;std::atomic<unsigned> calls=0;p.SetTargetBitrateBps(100000000);p.SetPacketSpacingRateBps(100000);
     p.Start([&](std::vector<uint8_t>&&,const char*){++calls;});p.EnqueuePacket(std::vector<uint8_t>(60000),"first",PacketPacingPriority::Normal,0);
     auto end=clockUs()+1000000;while(!calls&&clockUs()<end)std::this_thread::sleep_for(std::chrono::milliseconds(1));check(calls==1,"cancel test first dispatch");
     p.EnqueuePacket(std::vector<uint8_t>(1200),"cancel",PacketPacingPriority::Normal,0);std::this_thread::sleep_for(std::chrono::milliseconds(10));
     const auto start=clockUs();p.Stop();check(clockUs()-start<500000&&calls==1,"Stop did not cancel 4.8-second timer");}
    // Real receiver approval -> deliberately delayed hook -> budget admission.
    // Rejection must not debit; a subsequent complete ACK is still sent.
    {const auto dir=out/"deadline";std::filesystem::create_directories(dir);reach::BudgetTransport budget({},dir,3000000);budget.Start(clockUs());
     UdpReceiver r;r.SetH264RecoveryPolicy(190000,20000);std::atomic<unsigned> rejected=0;uint64_t forwarded=0;
     r.SetDatagramSendHook([](SOCKET,std::span<const uint8_t> b,const sockaddr_in&){return int(b.size());});
     r.SetDeadlineDatagramSendHook([&](SOCKET socket,std::span<const uint8_t> b,const sockaddr_in& addr,uint64_t deadline){
         forwarded=deadline;while(clockUs()<=deadline)std::this_thread::sleep_for(std::chrono::milliseconds(1));
         const auto result=budget.Send(false,socket,b,addr,deadline);if(result==reach::BudgetTransport::ExpiredBeforeAdmission)++rejected;return result;});
     check(r.Start(0,true,true),"deadline UDP start");SOCKET tx=socket(AF_INET,SOCK_DGRAM,IPPROTO_UDP);check(tx!=INVALID_SOCKET,"deadline UDP socket");
     auto data=packet(2,true);const auto send=clockUs()-100000;WriteU64BE(data.data()+24,send);WriteU32BE(data.data()+36,PacketFlag_KeyFrame|PacketFlag_LastChunk);
     sockaddr_in dest{};dest.sin_family=AF_INET;dest.sin_addr.s_addr=htonl(INADDR_LOOPBACK);dest.sin_port=htons(r.BoundPort());
     check(sendto(tx,reinterpret_cast<const char*>(data.data()),int(data.size()),0,reinterpret_cast<const sockaddr*>(&dest),sizeof(dest))==int(data.size()),"deadline test transmit");
     auto end=clockUs()+600000;while(!rejected&&clockUs()<end)std::this_thread::sleep_for(std::chrono::milliseconds(1));
     check(rejected>0&&forwarded==send+178000,"request cutoff not propagated/enforced");
     // A valid complete ACK packet, and exact/already-expired budget deadlines.
     AckPayload a{};a.frameId=2;a.receivedChunkCount=3;const auto n=CalculateAckPayloadSize(a);std::vector<uint8_t> ack(kRnvpHeaderV1Size+n);
     RnvpHeaderV1 h{};h.headerSize=kRnvpHeaderV1Size;h.packetType=uint8_t(PacketType::Ack);h.frameId=2;h.payloadSize=uint32_t(n);h.sequence=987;h.sendTimeUs=clockUs();
     EncodeRnvpHeaderV1(ack.data(),h);EncodeAckPayload(ack.data()+kRnvpHeaderV1Size,a);
     check(budget.Send(false,tx,ack,dest,clockUs())==reach::BudgetTransport::ExpiredBeforeAdmission,"equality expired budget gate");
     check(budget.Send(false,tx,ack,dest)==int(ack.size()),"complete ACK affected by missing-request deadline");
     r.Stop();closesocket(tx);budget.Finish();const auto summary=reach::ParseJson(reach::ReadFile(dir/"ip_budget_summary.json",100000));
     check(summary.At("attempted_ip_bytes").NumberValue()==double(ack.size()+28),"expired request debited IP budget");
     const auto journal=reach::ReadFile(dir/"deadline_admission.csv",100000);check(journal.find("admission_expired")!=std::string::npos,"expired admission not recorded");}
    std::cout<<"{\"passed\":true,\"checks\":"<<checks<<",\"precision_median_us\":"<<sorted[sorted.size()/2]<<"}\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}

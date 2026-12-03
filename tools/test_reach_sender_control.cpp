#define PACER_DEADLINE_ENTRY pacer_deadline_regression
#include "test_reach_pacer_deadline.cpp"
#undef PACER_DEADLINE_ENTRY
#include "../research/ReachSenderControl.h"
#include "../network/FeedbackSequenceWindow.h"
#include <map>
#include "test_reach_receiver_common.cpp"
#include "test_reach_delta_passive.cpp"
int main(int argc,char** argv){try{
    check(pacer_deadline_regression(argc,argv)==0,"pacer/deadline regression");
    receiverCommonTests(std::filesystem::path(argv[1])/"common_components");pacerOutcomeTests(std::filesystem::path(argv[1])/"common_components");
    deltaPassiveTests();
    using reach::SenderCongestion;using reach::AllowTransitionPacket;
    {SenderCongestion legacy(1250000),separate(1250000,true);
     legacy.Update(1000000,0);auto init=separate.Update(1000000,0);check(init.initialized&&init.reviewAfter==2000000,"recovery initialization clock");
     auto step=[](SenderCongestion& c,uint64_t at,uint64_t bytes,int lost=0){for(int i=0;i<10;++i)c.Observe(at-1,i<lost);return c.Update(at,bytes);};
     auto a=step(legacy,1200000,10000),b=step(separate,1200000,10000);
     check(a.after==1000000&&b.after==1000000&&b.lastRateChange==1200000&&b.reviewAfter==2200000&&!b.preservedReview,"actual decrease must restart review");
     for(uint64_t t=1400000;t<=2000000;t+=200000){a=step(legacy,t,10000);b=step(separate,t,10000);
         check(a.reviewAfter==t+1000000&&b.reviewAfter==2200000&&b.lastPressure==t&&b.lastRateChange==1200000&&b.preservedReview,"queue observation postponed separate review");}
     a=step(legacy,2200000,0);b=step(separate,2200000,0);
     check(a.after==1000000&&b.after==1100000&&b.reviewBefore==2200000&&b.reviewAfter==3200000,"exact review opportunity not restored");
     b=step(separate,2400000,0);check(b.after==1100000,"increase faster than one second");
     b=step(separate,3200000,0);check(b.after==1200000,"bounded cautious increase");
     b=step(separate,4200000,0);check(b.after==1250000&&b.encoder==687500,"upper clamp/source linkage");
     b=separate.Update(4199999,0);check(!b.updated,"backward clock advanced controller");
     for(int mode=0;mode<5;++mode){SenderCongestion guard(1250000,true);guard.Update(1000000,0);step(guard,1200000,10000);
         for(uint64_t t=1400000;t<=2000000;t+=200000)step(guard,t,10000);
         SenderCongestion::Step x;
         if(mode==0)x=step(guard,2200000,10000,1); // Queue and verified loss together.
         if(mode==1)x=guard.Update(2600000,10000); // Queue and silence together.
         if(mode==2)x=step(guard,2200000,2500); // 20 ms is not below low gate.
         if(mode==3){guard.Touch(2199999);x=guard.Update(2200000,0);} // No accepted samples.
         if(mode==4)x=step(guard,2200000,10000); // Still congested at due time.
         check(x.after==1000000,"recheck bypassed congestion/freshness/sample gate");
         if(mode<2)check(!x.preservedReview&&x.reviewAfter==(mode==0?3200000:3600000),"loss/silence failed to postpone review");
         if(mode==4)check(x.preservedReview&&x.reviewAfter==2200000,"due queue pressure lost review opportunity");
     }}
    {struct P{uint32_t sequence;};
     check(net::FeedbackSequenceWindow(std::vector<P>{{103},{101},{102}},3)==std::make_pair(101u,size_t(3)),"reordered feedback alias");
     check(net::FeedbackSequenceWindow(std::vector<P>{{100},{65635}},2)==std::make_pair(100u,size_t(2)),"exact uint16 window");
     check(net::FeedbackSequenceWindow(std::vector<P>{{100},{65636}},2)==std::make_pair(100u,size_t(1)),"wide span clamped");
     check(net::FeedbackSequenceWindow(std::vector<P>{{UINT32_MAX},{0}},2)==std::make_pair(UINT32_MAX,size_t(1)),"wrap alias");
     check(net::FeedbackSequenceWindow(std::vector<P>{},5).second==0,"empty feedback window");}
    {UdpReceiver r;std::mutex m;std::vector<std::pair<uint32_t,uint32_t>> received;
     r.SetDatagramSendHook([&](SOCKET,std::span<const uint8_t> b,const sockaddr_in&){RnvpHeaderV1 h{};
         if(DecodeRnvpHeaderV1(b.data(),b.size(),h)&&h.packetType==uint8_t(PacketType::TransportFeedback)){
             TransportFeedbackPayload f;if(DecodeTransportFeedbackPayload(b.data()+h.headerSize,h.payloadSize,f)){
                 std::lock_guard l(m);for(auto e:f.entries)if(e.flags&TransportFeedbackFlag_Received)received.push_back({h.streamId,f.baseSequence+e.sequenceDelta});}}
         return int(b.size());});
     check(r.Start(0,true,true),"feedback receiver start");SOCKET tx=socket(AF_INET,SOCK_DGRAM,IPPROTO_UDP);
     sockaddr_in d{};d.sin_family=AF_INET;d.sin_addr.s_addr=htonl(INADDR_LOOPBACK);d.sin_port=htons(r.BoundPort());
     for(uint32_t seq:{100,103,101}){auto p=packet(2,true);WriteU32BE(p.data()+8,seq);WriteU32BE(p.data()+12,7);WriteU64BE(p.data()+24,clockUs());
         check(sendto(tx,reinterpret_cast<const char*>(p.data()),int(p.size()),0,reinterpret_cast<const sockaddr*>(&d),sizeof(d))==int(p.size()),"feedback UDP send");}
     auto end=clockUs()+500000;while(clockUs()<end){bool done;{std::lock_guard l(m);done=received.size()>=3;}if(done)break;std::this_thread::sleep_for(std::chrono::milliseconds(1));}
     closesocket(tx);r.Stop();check(received==std::vector<std::pair<uint32_t,uint32_t>>({{7,100},{7,103},{7,101}}),"actual feedback stream/reorder corruption");}
    {using reach::SentFeedbackHistory;SentFeedbackHistory h;h.Reset(7);
     auto is=[&](uint32_t stream,uint32_t seq,uint64_t now,unsigned flags,const char* reason,int sample=-1){const auto r=h.Observe(stream,seq,now,flags);check(std::string(r.reason)==reason&&r.sample==sample,reason);};
     is(7,1,100,2,"no_send_history");h.Sent(7,1,200);is(8,1,201,2,"wrong_stream");is(7,1,199,2,"before_send");
     is(7,1,300,3,"invalid_flags");is(7,1,300,2,"pending_missing");is(7,1,400,2,"duplicate_missing");
     int losses=0;h.Expire(40299,[&](auto,auto){++losses;});check(losses==0,"missing wait strict lower bound");
     is(7,1,40299,1,"reordered_received",0);h.Expire(40300,[&](auto,auto){++losses;});check(losses==0,"received correction did not cancel missing");
     is(7,1,40301,1,"duplicate_received");is(7,1,40301,2,"missing_after_outcome");
     h.Sent(7,2,50000);is(7,2,50001,2,"pending_missing");h.Expire(90001,[&](auto seq,auto r){check(seq==2&&r.sample==1&&r.sent==50000,"expiry provenance");++losses;});
     h.Expire(90002,[&](auto,auto){++losses;});check(losses==1,"expiry duplicate counted");is(7,2,90003,1,"late_received_after_sample");
     h.Sent(7,3,100000);is(7,3,100001,1,"received",0);h.Sent(7,3,100002);is(7,3,100003,2,"ambiguous_sequence");
     h.Sent(7,UINT32_MAX,100010);h.Sent(7,0,100011);is(7,UINT32_MAX,100012,1,"received",0);is(7,0,100013,1,"received",0);
     h.Prune(2100011);check(h.Size()==0,"history TTL boundary");
     for(uint32_t i=0;i<5000;++i)h.Sent(7,i,2200000+i);check(h.Size()==4096,"history memory bound");
     is(7,0,2205000,2,"no_send_history");h.Reset(8);is(7,4999,2205001,2,"wrong_stream");is(8,4999,2205001,2,"no_send_history");
     SenderCongestion quiet(3500000);quiet.Update(1,0);quiet.Touch(600000);const auto step=quiet.Update(600001,0);
     check(step.samples==0&&step.after==3500000,"filtered reports confused with feedback silence");}
    {auto a=reach::AdmitTransition(1000000,1000,1000,1100000,1200000,5000,true);check(a.allowed&&a.estimateUs==20240,"short partial prefix rejected");
     check(!reach::AdmitTransition(1000000,0,1000,1100000,1200000,5000,true).allowed,"no partial prefix allowed");
     check(!reach::AdmitTransition(1000000,1000,1000,1100000,1200000,5000,false).allowed,"missing IDR allowed");
     check(!reach::AdmitTransition(1000000,3470,3470,1100000,1200000,5000,true).allowed,"40ms estimate equality allowed");
     check(!reach::AdmitTransition(1000000,1000,1000,1020240,1200000,5000,true).allowed,"old deadline equality allowed");
     check(!reach::AdmitTransition(1000000,1000,1000,1100000,1080240,5000,true).allowed,"IDR deadline equality allowed");
     check(!reach::AdmitTransition(1000000,1000,5000,1100000,1200000,5000,true).allowed,"local backlog ignored");}
    {reach::FoundationConfig c;c.stage="command_udp";c.task="T2";c.durationUs=1000000;c.physicsHz=100;c.cameraHz=30;c.controlHz=20;c.maxCatchupSteps=8;
     c.boundedLink=c.budgeted=c.stateFeedback=true;c.baseline="G4-04";c.senderSpacingConfigured=c.senderControlConfigured=true;c.senderSpacingRateBps=3500000;
     for(bool congestion:{false,true})for(bool transition:{false,true}){c.senderCongestion=congestion;c.senderTransition=transition;const auto p=reach::FoundationConfig::Parse(c.EffectiveJson());check(p.senderCongestion==congestion&&p.senderTransition==transition,"configuration roundtrip");}
     auto reject=[&](){bool bad=false;try{reach::FoundationConfig::Parse(c.EffectiveJson());}catch(...){bad=true;}check(bad,"invalid sender configuration accepted");};
     c.senderSpacingRateBps=999999;reject();c.senderSpacingRateBps=9000000;reject();c.senderSpacingRateBps=3500000;c.baseline="B1";reject();
     c.baseline="G4-04";c.senderCongestion=c.senderTransition=c.senderEvidenceConfigured=true;
     for(bool verified:{false,true})for(bool conditional:{false,true}){c.senderValidateFeedback=verified;c.senderConditionalTransition=conditional;const auto p=reach::FoundationConfig::Parse(c.EffectiveJson());check(p.senderValidateFeedback==verified&&p.senderConditionalTransition==conditional,"evidence configuration roundtrip");}
     c.senderCongestion=false;reject();c.senderCongestion=true;c.senderTransition=false;reject();
     c.senderTransition=true;c.senderRecoveryConfigured=true;c.senderValidateFeedback=true;
     for(bool enabled:{false,true}){c.senderFloorRecheck=enabled;const auto p=reach::FoundationConfig::Parse(c.EffectiveJson());check(p.senderRecoveryConfigured&&p.senderFloorRecheck==enabled,"recovery setting roundtrip");}
     c.senderValidateFeedback=false;reject();c.senderValidateFeedback=true;c.senderCongestion=false;reject();c.senderCongestion=true;
     c.senderRecoveryConfigured=c.senderFloorRecheck=false;
     c.senderEvidenceConfigured=c.senderValidateFeedback=c.senderConditionalTransition=false;
     check(!reach::FoundationConfig::Parse(c.EffectiveJson()).senderRetainInflight,"flight retention default changed");
     c.senderLifetimeConfigured=true;
     for(bool enabled:{false,true}){c.senderRetainInflight=enabled;const auto p=reach::FoundationConfig::Parse(c.EffectiveJson());check(p.senderLifetimeConfigured&&p.senderRetainInflight==enabled,"flight lifetime roundtrip");}
     c.senderControlConfigured=false;reject();c.senderControlConfigured=true;
     {auto json=c.EffectiveJson();const std::string needle="\"retain_inflight\":true";const auto at=json.find(needle);check(at!=std::string::npos,"flight fixture missing");json.replace(at,needle.size(),"\"retain_inflight\":1");bool bad=false;try{reach::FoundationConfig::Parse(json);}catch(...){bad=true;}check(bad,"nonboolean flight setting accepted");}
     c.senderLifetimeConfigured=c.senderRetainInflight=false;
     c.senderControlConfigured=c.senderSpacingConfigured=false;c.senderCongestion=c.senderTransition=false;c.baseline="G4-04";
     const auto p=reach::FoundationConfig::Parse(c.EffectiveJson());check(!p.senderControlConfigured&&!p.senderCongestion&&!p.senderTransition,"legacy defaults changed");}
    SenderCongestion c(3500000);check(!c.Update(1000000,0).updated,"controller initialization");
    for(int i=0;i<10;++i)c.Observe(1100000,i==0);
    check(!c.Update(1199999,0).updated,"rate changed before period");
    auto s=c.Update(1200000,0);check(s.after==2800000&&s.samples==10&&s.missing==1,"received loss decrease");
    check(s.encoder==1500000,"source ceiling");
    for(int i=0;i<8;++i)c.Observe(1300000,false);
    s=c.Update(1400000,30000);check(s.after==2240000&&std::string(s.reason)=="local_backlog","local queue decrease");
    s=c.Update(2000000,0);check(s.after==1792000&&std::string(s.reason)=="feedback_silence","silence decrease");
    for(uint64_t at=2200000;at<=6000000;at+=200000)c.Update(at,0);
    s=c.Update(6200000,0);check(s.after==1000000&&s.encoder==550000,"bounded minimum");
    for(uint64_t at=6400000;at<=7200000;at+=200000){for(int j=0;j<8;++j)c.Observe(at-1,false);s=c.Update(at,0);}
    check(s.after==1100000&&s.encoder==605000,"slow fresh-evidence increase");
    SenderCongestion clean(3500000);clean.Update(1,0);for(int i=0;i<8;++i)clean.Observe(1000000,false);
    check(clean.Update(1000001,0).after==3500000,"maximum clamp");
    check(AllowTransitionPacket(true,1000000,900000,2,3,1040000,2,true,false),"valid old prefix denied");
    check(!AllowTransitionPacket(true,1040000,900000,2,3,1040000,2,true,false),"grace equality accepted");
    check(!AllowTransitionPacket(true,1000000,800000,2,3,1040000,2,true,false),"capture expiry accepted");
    check(!AllowTransitionPacket(true,1000000,1000001,2,3,1040000,2,true,false),"future capture accepted");
    check(!AllowTransitionPacket(true,1000000,900000,2,3,1040000,3,true,false),"old packet after IDR start");
    check(!AllowTransitionPacket(true,1000000,900000,1,3,1040000,2,true,false),"two generations old");
    check(!AllowTransitionPacket(true,1000000,900000,2,3,1040000,2,false,false),"unoffered generation accepted");
    check(!AllowTransitionPacket(true,1000000,900000,2,3,1040000,2,true,true),"stale repair accepted");
    check(!AllowTransitionPacket(false,1000000,900000,2,3,1040000,2,true,false),"default guard changed");
    {PacketPacer p;p.SetTargetBitrateBps(100000000);p.SetPacketSpacingRateBps(3500000);p.SetFifoOrder(true);
     std::atomic<bool> entered=false,release=false;std::vector<int> order;std::mutex m;
     p.Start([&](std::vector<uint8_t>&& b,const char*){if(b[0]==1){entered=true;while(!release)std::this_thread::yield();}std::lock_guard l(m);order.push_back(b[0]);});
     p.EnqueuePacket(std::vector<uint8_t>(1244,1),"first",PacketPacingPriority::Normal,0);
     auto end=clockUs()+1000000;while(!entered&&clockUs()<end)std::this_thread::sleep_for(std::chrono::milliseconds(1));
     if(!entered){release=true;p.Stop();check(false,"FIFO fixture did not enter");}
     for(int i=2;i<=5;++i)p.EnqueuePacket(std::vector<uint8_t>(1244,uint8_t(i)),"ordered",i<4?PacketPacingPriority::Normal:i==4?PacketPacingPriority::High:PacketPacingPriority::Emergency,0);
     release=true;end=clockUs()+1000000;while(clockUs()<end){bool done;{std::lock_guard l(m);done=order.size()==5;}if(done)break;std::this_thread::sleep_for(std::chrono::milliseconds(1));}p.Stop();
     check(order==std::vector<int>({1,2,3,4,5}),"IDR/priority overtook old prefix");}
    {PacketPacer p;p.SetTargetBitrateBps(100000000);p.SetPacketSpacingRateBps(100000);std::atomic<bool> interval=false;
     std::vector<uint64_t> times;std::mutex m;
     p.SetObserver([&](const PacketPacer::Event& e){if(std::string(e.kind)=="sent_interval")interval=true;});
     p.Start([&](std::vector<uint8_t>&&,const char*){std::lock_guard l(m);times.push_back(clockUs());});
     p.EnqueuePacket(std::vector<uint8_t>(1244),"first",PacketPacingPriority::Normal,0);
     auto end=clockUs()+1000000;while(!interval&&clockUs()<end)std::this_thread::sleep_for(std::chrono::milliseconds(1));
     p.SetPacketSpacingRateBps(3500000);p.EnqueuePacket(std::vector<uint8_t>(1244),"second",PacketPacingPriority::High,0);
     end=clockUs()+1000000;while(clockUs()<end){bool done;{std::lock_guard l(m);done=times.size()==2;}if(done)break;std::this_thread::sleep_for(std::chrono::milliseconds(1));}p.Stop();
     check(times.size()==2&&times[1]-times[0]>=101760,"rate update erased owed interval");}
    std::cout<<"{\"passed\":true,\"checks\":"<<checks<<"}\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}

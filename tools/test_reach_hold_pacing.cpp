#define ORDER_ACK_ENTRY order_ack_regression_main
#include "test_reach_order_ack.cpp"
#undef ORDER_ACK_ENTRY
#include "../network/PacketPacer.h"
#include <mutex>
#ifndef HOLD_PACING_ENTRY
#define HOLD_PACING_ENTRY main
#endif
int HOLD_PACING_ENTRY(){try{
    check(order_ack_regression_main()==0,"order/ACK regression");
    for(bool hold:{false,true})for(bool passive:{false,true})for(bool key:{false,true}){
        FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrPassiveCompletion(passive);r.SetH264RequireCaptureForMissingAck(hold);
        auto p=packet(2,key);FrameAckInfo a;r.PushPacketWithAckInfo(p.data(),p.size(),1110000,&a);
        check(r.ApproveMissingAck(a,1110000,12000)==!hold,"LastChunk header gate");
        check(a.recoveryDeadlineUs==1200000,"holding changed provisional retention");
        if(hold){check(tick(r,1140000).nackAckInfos.empty(),"timer bypassed header gate");check(tick(r,1145000).nackAckInfos.empty(),"held request consumed retry");}
        push(r,0,1146000,key);
        check(r.ApproveMissingAck(a,1146000,12000),"received header failed to release hold");
        check(a.recoveryDeadlineUs==1190000,"received capture not tightened");
        // Existing FEC/arrival grace may defer the first eligible timer tick.
        if(hold){bool requested=false;for(uint64_t t=1146000;t<=1174000;t+=1000)requested|=!tick(r,t).nackAckInfos.empty();check(requested,"holding used retry slots or interval");}
        p=packet(1,key);check(r.PushPacketWithAckInfo(p.data(),p.size(),1174500,&a).has_value(),"holding destroyed retained fragments");
        check(r.ApproveMissingAck(a,1250000,12000),"holding suppressed complete ACK");
    }
    for(bool hold:{false,true})for(bool passive:{false,true}){
        FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrPassiveCompletion(passive);r.SetH264RequireCaptureForMissingAck(hold);
        push(r,2,1110000,true);
        check(tick(r,1186000).expiredFrameCount==(passive?0:1),"hold coupled to passive retention");
        check(tick(r,1200000).expiredFrameCount==(passive?1:0),"unknown header retained forever");
    }
    for(int bad:{0,1,2,3}){
        FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264RequireCaptureForMissingAck(true);
        auto p=packet(0,true);auto h=p.data()+kRnvpHeaderV1Size;
        if(bad==0)WriteU32BE(h,0);if(bad==1)WriteU32BE(h+4,9);if(bad==2)WriteU64BE(h+40,0);if(bad==3)WriteU64BE(h+40,1020000);
        FrameAckInfo a;r.PushPacketWithAckInfo(p.data(),p.size(),1110000,&a);check(!r.ApproveMissingAck(a,1120000,12000),"invalid header released hold");
    }
    // Actual UDP LastChunk with ample provisional slack must still be held.
    {UdpReceiver r;r.SetH264RecoveryPolicy(190000,20000);r.SetH264RequireCaptureForMissingAck(true);
     std::atomic<unsigned> held=0,missing=0;
     r.SetDatagramSendHook([&](SOCKET,std::span<const uint8_t> b,const sockaddr_in&){if(b.size()>=56&&b[5]==uint8_t(PacketType::Ack)&&ReadU32BE(b.data()+52))++missing;return int(b.size());});
     r.SetReassemblyObserver([&](const FrameAckInfo&,const char* e,const char*,uint64_t){if(std::string(e)=="missing-ack-held-capture-unknown")++held;});
     check(r.Start(0,true,true),"hold UDP start");SOCKET tx=socket(AF_INET,SOCK_DGRAM,IPPROTO_UDP);check(tx!=INVALID_SOCKET,"hold socket");
     auto p=packet(2,true);WriteU64BE(p.data()+24,clockUs());WriteU32BE(p.data()+36,PacketFlag_KeyFrame|PacketFlag_LastChunk);
     sockaddr_in d{};d.sin_family=AF_INET;d.sin_addr.s_addr=htonl(INADDR_LOOPBACK);d.sin_port=htons(r.BoundPort());
     check(sendto(tx,reinterpret_cast<const char*>(p.data()),int(p.size()),0,reinterpret_cast<const sockaddr*>(&d),sizeof(d))==int(p.size()),"hold UDP send");
     auto end=clockUs()+500000;while(clockUs()<end&&!held)std::this_thread::sleep_for(std::chrono::milliseconds(1));closesocket(tx);r.Stop();check(held&&missing==0,"UDP hold gate bypass");}
    // Exercise the real pacer worker, accumulated credit, all priorities,
    // spurious/enqueue wakes, expiry while waiting, and cancellation.
    {PacketPacer p;std::mutex m;std::vector<std::pair<uint64_t,size_t>> sent;
     p.SetTargetBitrateBps(100000000);p.SetPacketSpacingRateBps(1000000);
     p.Start([&](std::vector<uint8_t>&& b,const char*){std::lock_guard<std::mutex> l(m);sent.emplace_back(clockUs(),b.size());});
     for(auto priority:{PacketPacingPriority::Normal,PacketPacingPriority::High,PacketPacingPriority::Critical,PacketPacingPriority::Emergency})check(p.EnqueuePacket(std::vector<uint8_t>(1200),"spacing",priority,clockUs()+2000000),"enqueue");
     auto end=clockUs()+3000000;while(clockUs()<end){bool done;{std::lock_guard<std::mutex> l(m);done=sent.size()==4;}if(done)break;std::this_thread::sleep_for(std::chrono::milliseconds(1));}
     p.Stop();check(sent.size()==4,"spacing worker stalled");for(size_t i=1;i<sent.size();++i)check(sent[i].first-sent[i-1].first>=9824,"priority/credit bypassed IP spacing");
     sent.clear();p.SetPacketSpacingRateBps(100000);p.Start([&](std::vector<uint8_t>&& b,const char*){std::lock_guard<std::mutex> l(m);sent.emplace_back(clockUs(),b.size());});
     p.EnqueuePacket(std::vector<uint8_t>(1200),"first",PacketPacingPriority::Normal,clockUs()+1000000);
     end=clockUs()+1000000;while(clockUs()<end){bool done;{std::lock_guard<std::mutex> l(m);done=!sent.empty();}if(done)break;std::this_thread::sleep_for(std::chrono::milliseconds(1));}
     p.EnqueuePacket(std::vector<uint8_t>(1200),"expired",PacketPacingPriority::Emergency,clockUs()+1000);
     std::this_thread::sleep_for(std::chrono::milliseconds(150));p.Stop();check(sent.size()==1&&p.GetStats().deadlineDroppedPackets>0,"spacing dispatched expired repair");
     p.SetPacketSpacingRateBps(0);p.Start([](std::vector<uint8_t>&&,const char*){});auto start=clockUs();p.Stop();check(clockUs()-start<500000,"pacer stop blocked");}
    std::cout<<"{\"passed\":true,\"checks\":"<<checks<<"}\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}

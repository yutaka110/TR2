#include "../network/UdpReceiver.h"
#define main recovery_regression_main
#include "test_reach_recovery.cpp"
#undef main
#include <chrono>
#include <thread>
#include <atomic>
uint64_t clockUs(){return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();}
#ifndef ORDER_ACK_ENTRY
#define ORDER_ACK_ENTRY main
#endif
int ORDER_ACK_ENTRY(){try{
    check(recovery_regression_main()==0,"recovery regression");
    for(bool passive:{false,true})for(bool key:{false,true}){
        NetworkStats stats;FrameReassembler r(&stats);r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrPassiveCompletion(passive);
        push(r,0,1125000,key);auto last=packet(2,key);FrameAckInfo info;
        r.PushPacketWithAckInfo(last.data(),last.size(),1177000,&info);
        check(r.ApproveMissingAck(info,1177999,12000),"early LastChunk ACK blocked");
        check(info.recoveryDeadlineUs==1190000,"first timer not run: capture deadline missing");
        check(!r.ApproveMissingAck(info,1178000,12000),"LastChunk ACK bypassed exact cutoff");
        check(!r.ApproveMissingAck(info,1190000,12000),"expired missing ACK allowed");
        auto middle=packet(1,key);check(r.PushPacketWithAckInfo(middle.data(),middle.size(),1185000,&info).has_value(),"gate retired in-flight frame");
        check(r.ApproveMissingAck(info,1200000,12000),"complete ACK incorrectly suppressed");
    }
    {FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);auto p=packet(2,true);FrameAckInfo a;
     r.PushPacketWithAckInfo(p.data(),p.size(),1170000,&a);check(r.ApproveMissingAck(a,1179000,12000)&&a.recoveryDeadlineUs==1200000,"missing header provisional bound");
     push(r,0,1179000,true);check(!r.ApproveMissingAck(a,1179000,12000)&&a.recoveryDeadlineUs==1190000,"late header failed to tighten cached ACK");}
    {FrameReassembler r;auto p=packet(2,true);FrameAckInfo a;r.PushPacketWithAckInfo(p.data(),p.size(),1120000,&a);check(r.ApproveMissingAck(a,1300000,12000),"legacy policy changed");}
    {FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);auto p=packet(2,true);FrameAckInfo a;r.PushPacketWithAckInfo(p.data(),p.size(),1120000,&a);tick(r,1300000);check(!r.ApproveMissingAck(a,1300001,12000),"retired ACK candidate allowed");}
    for(uint64_t gap:{20000ull,80000ull}){
        JitterBuffer q(0,8);q.SetGapWaitUs(gap);CompletedFrame out;
        q.PushFrame(frame(2,100000));check(!q.TryPopReadyFrame(119999,out),"gap released early");
        check(q.TryPopReadyFrame(120000,out)==(gap==20000),"gap boundary mismatch");
        const auto result=q.PushFrame(frame(1,150000,true));
        check(bool(result.incomingOlderThanReleasedFrame)==(gap==20000),"overtaking witness incorrect");
        if(gap==80000){check(q.TryPopReadyFrame(150000,out)&&out.frameId==1,"delayed IDR not first");check(q.TryPopReadyFrame(150000,out)&&out.frameId==2,"contiguous P incurred extra wait");}
        q.Clear();q.PushFrame(frame(3,200000));check(!q.TryPopReadyFrame(200000+gap-1,out),"missing IDR wait too short");
        check(q.TryPopReadyFrame(200000+gap,out),"missing IDR wait unbounded");
    }
    // Exercise real recvfrom -> LastChunk ACK -> shared gate -> send hook.
    // First-arriving LastChunk has no V3 header: use the logged send-time bound.
    for(bool research:{false,true}){
        UdpReceiver r;if(research){r.SetH264RecoveryPolicy(190000,20000);r.SetH264IdrPassiveCompletion(true);}
        std::atomic<unsigned> missing=0,suppressed=0;
        r.SetDatagramSendHook([&](SOCKET,std::span<const uint8_t> bytes,const sockaddr_in&){
            if(bytes.size()>=56&&bytes[5]==static_cast<uint8_t>(PacketType::Ack)&&ReadU32BE(bytes.data()+52)>0)++missing;
            return static_cast<int>(bytes.size());});
        r.SetReassemblyObserver([&](const FrameAckInfo&,const char* event,const char*,uint64_t){if(std::string(event)=="missing-ack-suppressed-deadline")++suppressed;});
        check(r.Start(0,true,true),"UDP test startup");SOCKET tx=socket(AF_INET,SOCK_DGRAM,IPPROTO_UDP);check(tx!=INVALID_SOCKET,"UDP sender startup");
        auto p=packet(2,true);WriteU64BE(p.data()+24,clockUs()-181000);WriteU32BE(p.data()+36,PacketFlag_KeyFrame|PacketFlag_LastChunk);
        sockaddr_in dest{};dest.sin_family=AF_INET;dest.sin_addr.s_addr=htonl(INADDR_LOOPBACK);dest.sin_port=htons(r.BoundPort());
        check(sendto(tx,reinterpret_cast<const char*>(p.data()),static_cast<int>(p.size()),0,reinterpret_cast<const sockaddr*>(&dest),sizeof(dest))==static_cast<int>(p.size()),"UDP test send");
        const auto end=clockUs()+500000;while(clockUs()<end&&missing==0&&suppressed==0)std::this_thread::sleep_for(std::chrono::milliseconds(1));
        closesocket(tx);r.Stop();check(research?(suppressed>0&&missing==0):(missing>0),"LastChunk UDP path did not enforce selected policy");
    }
    std::cout<<"{\"passed\":true,\"checks\":"<<checks<<",\"synthetic_udp_cases\":2}\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}

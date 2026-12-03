#include "../network/FrameReassembler.h"
#include "../network/JitterBuffer.h"
#include <iostream>
#include <stdexcept>
using namespace net;
int checks=0;
void check(bool ok,const char* why){++checks;if(!ok)throw std::runtime_error(why);}
std::vector<uint8_t> packet(unsigned index,bool key=false){
    std::vector<uint8_t> au(2400,0x31),data(2456);
    H264AccessUnitPayloadHeader a{};a.frameId=1;a.width=640;a.height=360;a.accessUnitBytes=2400;a.nalUnitCount=1;
    a.cameraCaptureCompletedTimeUs=1000000;a.encoderOutputTimeUs=1009000;a.accessUnitCrc32=ComputeCrc32(au.data(),au.size());
    EncodeH264AccessUnitPayloadHeaderV3(data.data(),a);std::copy(au.begin(),au.end(),data.begin()+56);
    const auto offset=index*1200,n=static_cast<unsigned>((std::min)(size_t{1200},data.size()-offset));
    RnvpHeaderV1 h{};h.headerSize=kRnvpHeaderV1Size;h.frameId=1;h.streamId=1;h.sequence=index+1;h.chunkIndex=static_cast<uint16_t>(index);h.chunkCount=3;
    h.sendTimeUs=1010000;h.payloadSize=n;h.codecType=static_cast<uint8_t>(CodecType::H264);h.flags=key?PacketFlag_KeyFrame:0;
    std::vector<uint8_t> p(kRnvpHeaderV1Size+n);EncodeRnvpHeaderV1(p.data(),h);std::copy_n(data.data()+offset,n,p.data()+kRnvpHeaderV1Size);return p;
}
void push(FrameReassembler& r,unsigned i,uint64_t t,bool key=false){auto p=packet(i,key);r.PushPacket(p.data(),p.size(),t);}
FrameRecoveryActions tick(FrameReassembler& r,uint64_t t){return r.CollectRecoveryActions(t,25000,18000,110000,15000,2);}
CompletedFrame frame(unsigned id,uint64_t t,bool key=false){CompletedFrame f;f.frameId=id;f.streamId=1;f.codecType=CodecType::H264;f.receiveTimeUs=t;f.data.resize(57);H264AccessUnitPayloadHeader h{};h.frameId=id;h.width=640;h.height=360;h.accessUnitBytes=1;h.flags=key?H264AccessUnitFlag_DecoderSync:0;EncodeH264AccessUnitPayloadHeaderV3(f.data.data(),h);return f;}
int main(){try{
    {FrameReassembler r;push(r,0,1125000);check(tick(r,1125000).expiredFrameCount==1,"legacy timeout counterexample");}
    {FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);push(r,0,1125000);check(tick(r,1125000).expiredFrameCount==0,"premature expiration");push(r,1,1130000);auto p=packet(2);check(r.PushPacket(p.data(),p.size(),1131000).has_value(),"timely delta cannot complete");}
    for(bool key:{false,true}){FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);push(r,0,1125000,key);check(tick(r,1125000).expiredFrameCount==0,"initial expiry");check(tick(r,1190000).expiredFrameCount==1,"deadline extended by key rescue");}
    for(bool lateHeader:{false,true}){NetworkStats stats;FrameReassembler r(&stats);r.SetH264CaptureRecoveryWindowUs(190000);uint64_t deadline=0;r.SetObserver([&](const FrameAckInfo& a,const char*,const char*,uint64_t){deadline=a.recoveryDeadlineUs;});push(r,1,1125000);tick(r,1151000);if(lateHeader)push(r,0,1152000);tick(r,lateHeader?1176000:1186000);if(deadline!=(lateHeader?1190000:1200000))throw std::runtime_error("late="+std::to_string(lateHeader)+" deadline="+std::to_string(deadline));++checks;}
    {JitterBuffer q(0,32);q.SetGapWaitUs(20000);CompletedFrame o;q.PushFrame(frame(2,100000));check(!q.TryPopReadyFrame(110000,o),"overtaking P released");q.PushFrame(frame(1,111000,true));check(q.TryPopReadyFrame(111000,o)&&o.frameId==1,"IDR not recovered");check(q.TryPopReadyFrame(111000,o)&&o.frameId==2,"contiguous frame delayed");q.PushFrame(frame(4,120000));check(!q.TryPopReadyFrame(139999,o),"gap wait too short");check(q.TryPopReadyFrame(140000,o)&&o.frameId==4,"gap wait unbounded");check(q.PushFrame(frame(3,141000)).droppedFrames==1,"late history replayed");q.PushFrame(frame(9,142000,true));check(q.TryPopReadyFrame(142000,o)&&o.frameId==9,"IDR waited at gap");}
    {JitterBuffer q(0,32);CompletedFrame o;q.PushFrame(frame(2,100000));check(q.TryPopReadyFrame(100000,o),"default behavior changed");}
    std::cout<<"{\"passed\":true,\"checks\":"<<checks<<"}\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}}

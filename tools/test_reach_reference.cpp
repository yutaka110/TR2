#define main recovery_regression_main
#include "test_reach_recovery.cpp"
#undef main
#include "../research/ReachVisualControl.h"
int main(){try{
    check(recovery_regression_main()==0,"current policy regression");
    for(bool extended:{false,true}){
        FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);if(extended)r.SetH264IdrReferenceWindowUs(300000);
        push(r,0,1125000,true);push(r,1,1130000,true);tick(r,1190000);
        auto p=packet(2,true);auto f=r.PushPacket(p.data(),p.size(),1220000);
        check(f.has_value()==extended,"stale IDR reference window not separated");
    }
    {FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrReferenceWindowUs(300000);push(r,0,1125000);check(tick(r,1190000).expiredFrameCount==1,"P window changed");}
    {FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrReferenceWindowUs(300000);push(r,0,1125000,true);check(tick(r,1300000).expiredFrameCount==1,"reference expiry unbounded");}
    std::vector<uint8_t> luma(640*360);reach::MarkerRecognizer recognizer("T2",true);reach::ReceivedLuma im;
    im.data=luma.data();im.bytes=luma.size();im.frameId=im.streamId=1;im.captureUs=1000000;im.receivedUs=1220000;im.identityMatched=true;
    const auto rejected=recognizer.Process(im);check(!rejected.valid&&rejected.reason=="stale_at_receive","old reference accepted as observation");
    reach::VisualObservation o;o.valid=true;o.frameId=o.streamId=1;o.captureUs=1000000;o.receivedUs=1000001;o.positionErrorM=.01;o.yawErrorRad=.01;
    reach::RemoteTaskController control("T2",.75);auto c=control.Update(o,1220000);check(c.v==0&&c.w==0&&c.reason=="observation_expired","old image drove robot");
    {FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrPassiveCompletion(true);push(r,0,1125000,true);push(r,1,1130000,true);
     r.CollectRecoveryActions(1151000,25000,20000,110000,12000,2);r.CollectRecoveryActions(1171000,25000,20000,110000,12000,2);
     auto a=r.CollectRecoveryActions(1178000,25000,20000,110000,12000,2);check(a.expiredFrameCount==0,"in-flight IDR retired at NACK cutoff");check(a.nackAckInfos.empty(),"late NACK emitted");
     auto p=packet(2,true);check(r.PushPacket(p.data(),p.size(),1185000).has_value(),"original last fragment could not finish");}
    {FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrPassiveCompletion(true);push(r,0,1125000,true);check(tick(r,1190000).expiredFrameCount==1,"passive mode relaxed hard deadline");}
    {NetworkStats stats;FrameReassembler r(&stats);r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrPassiveCompletion(true);
     unsigned waits=0;r.SetObserver([&](const FrameAckInfo& a,const char* event,const char*,uint64_t){if(std::string(event)=="idr-passive-wait"){++waits;check(a.keyFrame&&a.recoveryDeadlineUs==1190000&&a.missingChunkCount==1,"invalid wait evidence");}});
     push(r,0,1125000,true);push(r,1,1130000,true);
     const auto a=r.CollectRecoveryActions(1151000,25000,20000,110000,12000,2);check(!a.nackAckInfos.empty(),"test has no preflight candidate");
     FrameAckInfo fresh;check(!r.RefreshNackAckInfo(a.nackAckInfos.front(),1178000,12000,fresh),"queued NACK crossed passive cutoff");
     r.CollectRecoveryActions(1178000,25000,20000,110000,12000,2);r.CollectRecoveryActions(1179000,25000,20000,110000,12000,2);
     check(waits==1,"passive wait journal duplicated/missing");}
    {FrameReassembler r;r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrPassiveCompletion(true);push(r,0,1125000);check(tick(r,1175000).expiredFrameCount==1,"passive altered P cutoff");}
    std::cout<<"{\"passed\":true,\"checks\":"<<checks<<"}\n";return 0;
}catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 1;}}

// Fixed-delivery structural replay, NOT a codec or closed-loop performance test.
#include "../network/FrameReassembler.h"
#include "../network/JitterBuffer.h"
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
using namespace net;
int main(int argc,char**argv){try{
    if(argc!=5&&argc!=6&&argc!=7)throw std::runtime_error("input.tsv events.csv idr_window_us gap_wait_us [passive [buffer_frames]]");
    const auto idrWindow=std::stoull(argv[3]),gap=std::stoull(argv[4]);
    if((idrWindow!=190000&&idrWindow!=300000)||(gap!=20000&&gap!=80000))throw std::runtime_error("undeclared factor");
    const auto buffer=argc==7?std::stoul(argv[6]):32;if(buffer!=8&&buffer!=32)throw std::runtime_error("undeclared buffer capacity");
    FrameReassembler r;JitterBuffer q(0,static_cast<uint32_t>(buffer));r.SetH264CaptureRecoveryWindowUs(190000);r.SetH264IdrReferenceWindowUs(idrWindow);q.SetGapWaitUs(gap);
    if(argc>=6){if(std::string(argv[5])!="passive")throw std::runtime_error("invalid passive option");r.SetH264IdrPassiveCompletion(true);}
    std::ifstream input(argv[1]);std::ofstream log(argv[2]);if(!input||!log)throw std::runtime_error("cannot open replay input/output");
    log<<"event,time_us,frame_id,capture_us,idr,chain_eligible,timely,stale_reference\n";
    uint64_t packets=0,complete=0,completeIdr=0,expired=0,overtaken=0,released=0,chain=0,timely=0,staleIdr=0,freshAfterStale=0,gaps=0;
    uint64_t lastTime=0,tickTime=0;uint32_t last=0,stream=0;bool initialized=false,synced=false,staleRoot=false;
    auto drain=[&](uint64_t now){CompletedFrame f;while(q.TryPopReadyFrame(now,f)){
        ++released;H264AccessUnitPayloadHeader h{};if(!DecodeH264AccessUnitPayloadHeader(f.data.data(),f.data.size(),h))throw std::runtime_error("bad completed header");
        const bool idr=(h.flags&H264AccessUnitFlag_DecoderSync)!=0;
        if(f.streamId!=stream){stream=f.streamId;last=0;initialized=synced=staleRoot=false;}
        bool eligible=false;
        if(!initialized){if(idr){initialized=true;synced=true;last=f.frameId;eligible=true;}}
        else if(f.frameId>last){if(f.frameId!=last+1){synced=false;staleRoot=false;++gaps;}last=f.frameId;if(idr)synced=true;eligible=synced;}
        const bool fresh=now>=h.cameraCaptureCompletedTimeUs&&now-h.cameraCaptureCompletedTimeUs<=200000;
        if(idr&&eligible){staleRoot=!fresh;if(staleRoot)++staleIdr;}
        if(eligible){++chain;if(fresh){++timely;if(staleRoot&&!idr)++freshAfterStale;}}
        log<<"release,"<<now<<','<<f.frameId<<','<<h.cameraCaptureCompletedTimeUs<<','<<idr<<','<<eligible<<','<<fresh<<','<<staleRoot<<'\n';
    }};
    auto tick=[&](uint64_t now){expired+=r.CollectRecoveryActions(now,25000,20000,110000,12000,2).expiredFrameCount;drain(now);};
    uint64_t now;std::string hex;
    while(input>>now>>hex){
        if(now<lastTime||hex.size()%2)throw std::runtime_error("invalid fixed delivery order");
        if(!tickTime)tickTime=now;
        while(tickTime<=now){tick(tickTime);tickTime+=1000;}
        std::vector<uint8_t> p;for(size_t i=0;i<hex.size();i+=2)p.push_back(static_cast<uint8_t>(std::stoul(hex.substr(i,2),nullptr,16)));
        auto f=r.PushPacket(p.data(),p.size(),now);++packets;lastTime=now;
        if(f){H264AccessUnitPayloadHeader h{};if(!DecodeH264AccessUnitPayloadHeader(f->data.data(),f->data.size(),h))throw std::runtime_error("invalid completion");
            const bool idr=(h.flags&H264AccessUnitFlag_DecoderSync)!=0;++complete;completeIdr+=idr;
            log<<"complete,"<<now<<','<<f->frameId<<','<<h.cameraCaptureCompletedTimeUs<<','<<idr<<",0,0,0\n";
            const auto fid=f->frameId;const auto capture=h.cameraCaptureCompletedTimeUs;auto result=q.PushFrame(std::move(*f));
            if(result.incomingOlderThanReleasedFrame){++overtaken;log<<"overtaken,"<<now<<','<<fid<<','<<capture<<','<<idr<<",0,0,0\n";}
        }tick(now);
    }
    while(tickTime<=lastTime+500000){tick(tickTime);tickTime+=1000;}
    std::cout<<"{\"packets\":"<<packets<<",\"completed\":"<<complete<<",\"completed_idr\":"<<completeIdr<<",\"expired\":"<<expired<<",\"overtaken\":"<<overtaken<<",\"released\":"<<released<<",\"chain_eligible\":"<<chain<<",\"timely_chain_eligible\":"<<timely<<",\"stale_idr_chain_roots\":"<<staleIdr<<",\"fresh_after_stale_idr\":"<<freshAfterStale<<",\"gaps\":"<<gaps<<"}\n";
    return 0;
}catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 1;}}

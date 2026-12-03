#ifndef NOMINMAX
#define NOMINMAX
#endif
#include "../research/ReachLivePanel.h"
#include <filesystem>
#include <fstream>
#include <iostream>
#include <thread>
#pragma comment(lib,"gdi32.lib")
#pragma comment(lib,"user32.lib")
int checks=0;
void check(bool v,const char* why){++checks;if(!v)throw std::runtime_error(why);}
void preview(const std::filesystem::path& out,const reach::LivePipelineView& v,uint64_t now,uint64_t cap,bool ended){
    HDC dc=CreateCompatibleDC(nullptr);BITMAPINFO bi{};bi.bmiHeader.biSize=sizeof(BITMAPINFOHEADER);
    bi.bmiHeader.biWidth=1140;bi.bmiHeader.biHeight=-750;bi.bmiHeader.biPlanes=1;bi.bmiHeader.biBitCount=32;
    void* bits=nullptr;auto bm=CreateDIBSection(dc,&bi,DIB_RGB_COLORS,&bits,nullptr,0);auto old=SelectObject(dc,bm);
    reach::LiveFill(dc,{0,0,1140,750},RGB(241,245,250));
    reach::LiveText(dc,36,405,1040,30,L"ライブ表示部品の描画検査（合成入力・研究結果ではありません）",22,RGB(24,46,70));
    reach::DrawLivePipeline(dc,v,now,cap,ended);GdiFlush();
    BITMAPFILEHEADER h{};h.bfType=0x4d42;h.bfOffBits=sizeof(h)+sizeof(BITMAPINFOHEADER);h.bfSize=h.bfOffBits+1140*750*4;
    std::ofstream f(out,std::ios::binary);f.write((char*)&h,sizeof(h));f.write((char*)&bi.bmiHeader,sizeof(BITMAPINFOHEADER));f.write((char*)bits,1140*750*4);
    SelectObject(dc,old);DeleteObject(bm);DeleteDC(dc);check(f.good(),"preview export");
}
int main(int argc,char** argv){try{
    using namespace reach;LivePipeline p;uint64_t now=1000000;
    auto event=[&](const char* kind,unsigned id,const char* reason){p.Event({kind,id,1,++now,900000,1,0,false,true,reason});};
    check(p.Snapshot().stages[2].count==0,"initial state falsely decoded");
    net::FrameAckInfo a{};a.valid=true;a.frameId=71;a.streamId=1;a.receivedChunkCount=1;a.chunkCount=3;a.missingChunkCount=2;a.recoveryDeadlineUs=1190000;
    p.Arrival(a,now);p.Recovery(a,"delta-passive-enter","request_slack",++now);a.receivedChunkCount=2;a.missingChunkCount=1;p.Arrival(a,++now);
    auto v=p.Snapshot();check(v.stages[0].count==2&&v.received==2&&v.stages[0].reason=="delta_passive","passive partial arrival");
    event("reassembled",71,"before_au_validation");event("au_validated",71,"crc_nal_flags_valid");event("input_accepted",71,"process_input_ok");
    v=p.Snapshot();check(v.stages[1].count==1&&v.stages[2].count==0&&v.stages[2].reason=="decoder_output_wait","completion counted as decode");
    event("reference_uncertain",71,"frame_gap");event("input_abandoned",71,"frame_gap");
    check(p.Snapshot().stages[2].count==0&&p.Snapshot().stages[2].rejected==1,"abandon counted as output");
    event("input_rejected",73,"awaiting_idr");event("recognition_rejected",70,"pose_reacquiring");event("control_rejected",70,"observation_expired");
    v=p.Snapshot();check(v.stages[2].reason=="awaiting_idr"&&v.stages[4].reason=="observation_expired","stop reasons not separated");
    check(v.stages[4].count==0&&v.stages[4].rejected==1,"stop command counted as image use");
    auto out=std::filesystem::path(argv[1]);std::filesystem::create_directories(out);preview(out/"waiting.bmp",v,1300000,900000,false);
    p.Event({"decoded_output",69,1,1,0,0,0,false,false,"old_event"});
    check(p.Snapshot().stages[2].reason=="awaiting_idr"&&p.Snapshot().stages[2].count==1,"old producer event rewound status");
    event("decoded_output",85,"pixels_and_pts_verified");event("recognition_accepted",85,"ok");
    event("control_used",85,"image_feedback");event("control_used",85,"image_feedback");v=p.Snapshot();
    check(v.stages[2].reason=="decoded"&&v.stages[3].count==1&&v.stages[4].count==2,"recovery/count units");
    preview(out/"running.bmp",v,now,now-50000,false);preview(out/"finished.bmp",v,now+1000000,now-50000,true);
    check(LiveAge(1200000,1000000)==200&&LiveAge(1201000,1000000)==201,"freshness boundary");
    check(!LiveImageStale(1200000,1000000)&&LiveImageStale(1200001,1000000)&&!LiveImageStale(1200001,0),"sub-ms stale boundary");
    check(LiveReason("unknown_failure")==L"詳細コードを確認","unknown reason falsely successful");
    a.frameId=90;p.Recovery(a,"expired","expired",++now);check(p.Snapshot().stages[0].reason=="recovery_expired","expiry missing");
    LivePipeline threads;
    std::thread t1([&]{for(int i=0;i<500;++i)threads.Event({"decoded_output",unsigned(i+1),1,uint64_t(i+1),0,0,0,false,true,"ok"});});
    std::thread t2([&]{for(int i=0;i<500;++i)threads.Event({"control_rejected",unsigned(i+1),1,uint64_t(i+1),0,0,0,false,false,"no_image"});});
    for(int i=0;i<500;++i)threads.Snapshot();t1.join();t2.join();
    check(threads.Snapshot().stages[2].count==500&&threads.Snapshot().stages[4].rejected==500,"concurrent snapshot lost events");
    std::cout<<"{\"passed\":true,\"checks\":"<<checks<<"}\n";
    return 0;
}catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}}

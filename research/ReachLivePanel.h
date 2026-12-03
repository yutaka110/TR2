#pragma once
#include "ReachLivePipeline.h"
#include <winsock2.h>
#include <Windows.h>
#include <algorithm>

namespace reach {
inline void LiveText(HDC dc,int x,int y,int w,int h,const std::wstring& text,int size,COLORREF color,bool bold=false){
    HFONT font=CreateFontW(-size,0,0,0,bold?FW_SEMIBOLD:FW_NORMAL,FALSE,FALSE,FALSE,DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,CLEARTYPE_QUALITY,DEFAULT_PITCH,L"Yu Gothic UI");
    auto old=SelectObject(dc,font);SetBkMode(dc,TRANSPARENT);SetTextColor(dc,color);RECT r{x,y,x+w,y+h};
    DrawTextW(dc,text.c_str(),-1,&r,DT_LEFT|DT_WORDBREAK|DT_NOPREFIX);SelectObject(dc,old);DeleteObject(font);
}
inline void LiveFill(HDC dc,RECT r,COLORREF c){auto b=CreateSolidBrush(c);FillRect(dc,&r,b);DeleteObject(b);}
inline std::wstring LiveCode(const std::string& s){return std::wstring(s.begin(),s.end());} // Protocol reason codes are ASCII.
inline uint64_t LiveAge(uint64_t now,uint64_t at){return now>=at?(now-at)/1000:0;}
inline bool LiveImageStale(uint64_t now,uint64_t capture){return capture&&now>=capture&&now-capture>200000;}
// The identical GDI renderer is used by WM_PAINT and deterministic layout previews.
inline void DrawLivePipeline(HDC dc,const LivePipelineView& p,uint64_t now,uint64_t capture,bool ended,uint64_t snapshotUs=0){
    const wchar_t* names[]={L"1  到着中",L"2  完成",L"3  復号",L"4  認識",L"5  制御判断"};
    const wchar_t* units[]={L"受信パケット",L"再構成画像",L"実出力画像",L"採用画像",L"画像使用判断"};
    for(int i=0;i<5;++i){const auto& s=p.stages[i];const int x=36+i*210;
        LiveFill(dc,{x,468,x+200,586},RGB(255,255,255));
        const bool ok=s.reason=="receiving"||s.reason=="chunks_complete"||s.reason=="assembled"||s.reason=="validated"||s.reason=="dequeued"||s.reason=="decoded"||s.reason=="recognized"||s.reason=="image_feedback";
        LiveFill(dc,{x,468,x+200,472},s.reason=="not_started"?RGB(145,158,174):ok?RGB(32,139,143):RGB(202,139,45));
        LiveText(dc,x+10,477,180,25,names[i],19,RGB(24,46,70),true);
        LiveText(dc,x+10,500,180,19,std::to_wstring(s.count)+L" "+units[i],15,RGB(38,84,109));
        auto detail=L"#"+std::to_wstring(s.frame)+L"  拒否/破棄 "+std::to_wstring(s.rejected);
        if(i==0)detail=L"#"+std::to_wstring(s.frame)+L"  "+std::to_wstring(p.received)+L" / "+std::to_wstring(p.total)+L" 断片";
        LiveText(dc,x+10,520,180,19,detail,14,RGB(78,100,121));
        LiveText(dc,x+10,540,180,32,LiveReason(s.reason),14,RGB(24,46,70));
        LiveText(dc,x+10,573,180,13,LiveCode(s.reason),11,RGB(78,100,121));
    }
    std::wstring freshness=capture?L"表示画像の現在年齢 "+std::to_wstring(LiveAge(now,capture))+L" ms" : L"表示できる画像を待っています";
    if(LiveImageStale(now,capture))freshness+=L"  ［200 ms超・最後の画像を保持］";
    if(ended)freshness=L"実行終了／最終状態   "+freshness;
    else if(snapshotUs&&LiveAge(now,snapshotUs)>1000)freshness+=L"  ／状態更新が1秒以上停止";
    LiveText(dc,36,591,1040,24,freshness,16,LiveImageStale(now,capture)?RGB(173,78,32):RGB(24,112,86),true);
    const auto& c=p.stages[4];
    std::wstring status=L"制御の直近理由: "+LiveReason(c.reason)+L" ["+LiveCode(c.reason)+L"]";
    if(c.eventUs)status+=L"  / "+std::to_wstring(LiveAge(now,c.eventUs))+L" ms前";
    LiveText(dc,36,616,1040,23,status,15,RGB(38,84,109));
    std::wstring problem=L"直近の拒否・破棄: "+LiveReason(p.problem)+L" ["+LiveCode(p.problem)+L"]  #"+std::to_wstring(p.problemFrame);
    if(p.problemUs)problem+=L"  / "+std::to_wstring(LiveAge(now,p.problemUs))+L" ms前（履歴）";
    LiveText(dc,36,639,1040,23,problem,14,RGB(115,74,53));
}
}

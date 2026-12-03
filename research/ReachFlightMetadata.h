#pragma once
#include "ReachActionModel.h"
#include <bitset>
#include <map>
namespace reach {
// Bounded metadata only: no encoded pixels, payload, repair requests or pointers.
struct OriginalFragments {
    static constexpr size_t MaxChunks=656;
    std::bitset<MaxChunks*2> sent;
    static size_t Count(uint64_t bytes,uint16_t group){
        const auto n=(bytes+1199)/1200;size_t total=static_cast<size_t>(n);
        if(group)for(uint64_t i=0;i<n;i+=group)if(n-i>1)++total;
        return total;
    }
    static bool Valid(uint64_t bytes,uint16_t group,bool fec,uint16_t index,uint16_t chunks){
        if(!bytes||bytes>786432||(group!=0&&group!=2&&group!=4&&group!=8))return false;
        const auto n=(bytes+1199)/1200;
        return chunks==n&&index<n&&(!fec||(group&&index%group==0&&n-index>1));
    }
    bool Mark(uint64_t bytes,uint16_t group,bool fec,uint16_t index,uint16_t chunks){
        if(!Valid(bytes,group,fec,index,chunks))return false;
        const auto key=static_cast<size_t>(index)+(fec?MaxChunks:0);const bool fresh=!sent[key];sent.set(key);return fresh;
    }
    size_t Remaining(uint64_t bytes,uint16_t group)const{return Count(bytes,group)-sent.count();}
};
struct FlightAuthorization {
    ActionFrame frame;uint64_t offeredDecision=0;uint16_t group=0;OriginalFragments original;
};
class FlightMetadata {
    std::map<uint32_t,FlightAuthorization> entries_;
public:
    static constexpr size_t Capacity=16;
    size_t Size()const{return entries_.size();}
    FlightAuthorization* Find(uint32_t id){auto it=entries_.find(id);return it==entries_.end()?nullptr:&it->second;}
    void Erase(uint32_t id){entries_.erase(id);}
    const char* Retain(const FlightAuthorization& e,uint64_t now,uint32_t stream,uint64_t generation){
        DecisionSnapshot s;s.now=now;s.generation=generation;s.hasFrame=true;s.frame=e.frame;
        if(ActionFrameCheck(s)!="eligible")return "invalid_frame";
        if(e.frame.stream!=stream)return "stream_changed";
        if(!e.frame.offered||!e.offeredDecision)return "not_offered";
        if(e.group!=0&&e.group!=2&&e.group!=4&&e.group!=8)return "invalid_group";
        if(!e.original.Remaining(e.frame.bytes,e.group))return "already_complete";
        if(entries_.count(e.frame.id))return "duplicate";
        if(entries_.size()>=Capacity)return "capacity_rejected";
        entries_.emplace(e.frame.id,e);return "retained";
    }
    template<class F> void Prune(uint64_t now,uint32_t stream,uint64_t generation,F released){
        for(auto it=entries_.begin();it!=entries_.end();){
            const auto& e=it->second;const char* reason=e.frame.stream!=stream?"stream_changed":e.frame.generation!=generation?"generation_changed":
                now<e.frame.capture?"future_capture":now-e.frame.capture>=200000?"deadline":nullptr;
            if(reason){released(e,reason);it=entries_.erase(it);}else ++it;
        }
    }
    template<class F> void Clear(F released){while(!entries_.empty()){auto it=entries_.begin();released(it->second,"shutdown");entries_.erase(it);}}
};
}

#pragma once
#include <algorithm>
#include <cstddef>
#include <cstdint>
namespace net {
// Preserve arrival order, but choose a base that represents every sequence
// exactly. A wider span (including uint32 wrap) is split, never clamped/aliased.
template<class Queue> std::pair<uint32_t,size_t> FeedbackSequenceWindow(const Queue& pending,size_t limit){
    if(pending.empty()||!limit)return {0,0};
    uint32_t low=pending.front().sequence,high=low;size_t count=0;
    for(;count<(std::min)(limit,pending.size());++count){
        const auto l=(std::min)(low,pending[count].sequence),h=(std::max)(high,pending[count].sequence);
        if(uint64_t(h)-l>65535)break;low=l;high=h;
    }
    return {low,count};
}
}

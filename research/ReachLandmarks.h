#pragma once
#include <array>
#include <cstdint>
#include <sstream>
#include <string>

namespace reach {
// Public calibration map, identical at camera and receiver. No dynamic state.
struct RouteLandmark { double x,y,z,side; uint16_t pattern; };
inline constexpr std::array<RouteLandmark,18> RouteLandmarks{{
    {.8,-.30,.35,.12,0x123f},{.8,.30,.35,.12,0x12cf},
    {1.4,-.30,.55,.12,0x12f3},{1.4,.30,.55,.12,0x12fc},
    {2.,-.30,.35,.12,0x1357},{2.,.30,.35,.12,0x136b},
    {2.6,-.30,.55,.12,0x139b},{2.6,.30,.55,.12,0x13a7},
    {3.2,-.30,.35,.12,0x145f},{3.2,.30,.35,.12,0x14b7},
    {3.8,-.30,.55,.12,0x14ee},{3.8,.30,.55,.12,0x14f9},
    {4.4,-.30,.35,.12,0x152f},{4.4,.30,.35,.12,0x1575},
    {5.,-.30,.55,.12,0x157a},{5.,.30,.55,.12,0x159d},
    {5.6,-.30,.35,.12,0x15c7},{5.6,.30,.35,.12,0x1667}
}};
inline std::string RouteLandmarksJson(){
    std::ostringstream out;out<<"{\"version\":\"route_landmarks_v3\",\"scope\":\"fixed calibrated virtual visual surfaces; not new collision geometry\",\"minimum_distinct_markers\":2,\"markers\":[";
    for(size_t i=0;i<RouteLandmarks.size();++i){const auto&m=RouteLandmarks[i];if(i)out<<',';
        out<<"{\"id\":"<<i<<",\"x\":"<<m.x<<",\"y\":"<<m.y<<",\"z\":"<<m.z<<",\"side\":"<<m.side<<",\"pattern\":"<<m.pattern<<'}';}
    out<<"]}";return out.str();
}
}

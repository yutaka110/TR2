#include "../research/ReachExecutionContext.h"
#include <iostream>
int main(){
    if(!reach::ExecutionContext{false,0}.AllowsVideo()||reach::ExecutionContext{true,0}.AllowsVideo()||
        reach::ExecutionContext{false,5}.AllowsVideo()||reach::ExecutionContext{true,5}.AllowsVideo())return 1;
    const auto c=reach::ReadExecutionContext();
    std::cout<<"{\"policy_checks\":4,\"app_container\":"<<(c.appContainer?"true":"false")
        <<",\"query_error\":"<<c.error<<",\"video_supported\":"<<(c.AllowsVideo()?"true":"false")<<"}\n";
    return c.error?1:0;
}

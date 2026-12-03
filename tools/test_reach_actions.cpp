#include "../research/ReachActionModel.h"
#include "../research/ReachIpBudget.h"
#include "../research/ReachFlightMetadata.h"
#include <iostream>
#include <stdexcept>
using namespace reach;
static int checks=0;
static void check(bool v){++checks;if(!v)throw std::runtime_error("action check "+std::to_string(checks));}
int main(){try{
    const auto previousChecks=checks;
    // Unique DATA/FEC completion, including singleton tail and maximum AU size.
    for(uint64_t bytes:{1ull,1200ull,1201ull,2399ull,2400ull,2500ull,786432ull})for(uint16_t group:{0,2,4,8}){
        OriginalFragments p;const auto chunks=uint16_t((bytes+1199)/1200);size_t expected=chunks;
        if(group)for(uint16_t i=0;i<chunks;i+=group)if(chunks-i>1)++expected;
        check(p.Remaining(bytes,group)==expected);
        for(uint16_t i=0;i<chunks;++i){check(p.Mark(bytes,group,false,i,chunks));check(!p.Mark(bytes,group,false,i,chunks));}
        for(uint16_t i=0;i<chunks;++i){const bool selected=group&&i%group==0&&chunks-i>1;
            check(p.Mark(bytes,group,true,i,chunks)==selected);check(!p.Mark(bytes,group,true,i,chunks));}
        check(!p.Mark(bytes,group,false,chunks,chunks));check(!p.Mark(bytes,group,false,0,chunks+1));check(p.Remaining(bytes,group)==0);
    }
    check(!OriginalFragments::Valid(0,4,false,0,0));check(!OriginalFragments::Valid(786433,4,false,0,656));
    check(!OriginalFragments::Valid(2500,3,false,0,3));
    FlightAuthorization a;a.frame={91,7,5,1000000,2500,false,true};a.offeredDecision=13;a.group=4;
    a.original.Mark(2500,4,false,0,3);a.original.Mark(2500,4,false,1,3);
    FlightMetadata flight;
    auto retain=[&](const FlightAuthorization& x,uint64_t now){return std::string(flight.Retain(x,now,7,5));};
    // Four newer candidates can evict frame 91 at 139 ms without losing its last DATA or FEC authorization.
    check(retain(a,1139000)=="retained");check(flight.Size()==1);check(flight.Find(91)->original.Remaining(2500,4)==2);
    check(retain(a,1139001)=="duplicate");
    auto* pending=flight.Find(91);check(pending->original.Mark(2500,4,true,0,3));check(pending->original.Remaining(2500,4)==1);
    check(!pending->original.Mark(2500,4,true,0,3));check(pending->original.Remaining(2500,4)==1);
    check(pending->original.Mark(2500,4,false,2,3));check(pending->original.Remaining(2500,4)==0);
    const auto complete=*pending;flight.Erase(91);check(!flight.Find(91));check(retain(complete,1140000)=="already_complete");
    auto bad=a;bad.frame.offered=false;check(retain(bad,1140000)=="not_offered");bad=a;bad.offeredDecision=0;check(retain(bad,1140000)=="not_offered");
    bad=a;bad.group=3;check(retain(bad,1140000)=="invalid_group");bad=a;bad.frame.stream=8;check(retain(bad,1140000)=="stream_changed");
    bad=a;bad.frame.generation=6;check(retain(bad,1140000)=="invalid_frame");
    check(retain(a,999999)=="invalid_frame");check(retain(a,1200000)=="invalid_frame");check(retain(a,1199999)=="retained");
    std::vector<std::string> reasons;auto released=[&](const auto&,const char* reason){reasons.emplace_back(reason);};
    flight.Prune(1199999,7,5,released);check(flight.Size()==1&&reasons.empty());flight.Prune(1200000,7,5,released);check(flight.Size()==0&&reasons.back()=="deadline");
    for(const auto reason:{"generation_changed","stream_changed","future_capture"}){
        check(retain(a,1100000)=="retained");const std::string r=reason;
        flight.Prune(r=="future_capture"?999999:1100000,r=="stream_changed"?8:7,r=="generation_changed"?6:5,released);
        check(flight.Size()==0&&reasons.back()==r);
    }
    for(uint32_t id=1;id<=FlightMetadata::Capacity;++id){auto x=a;x.frame.id=id;check(retain(x,1100000)=="retained");}
    check(retain(a,1100000)=="capacity_rejected");check(flight.Size()==16&&flight.Find(1)&&!flight.Find(91));
    size_t remaining=16;flight.Clear([&](const auto&,const char* reason){check(flight.Size()==remaining--);check(std::string(reason)=="shutdown");});check(!flight.Size()&&!remaining);
    std::cout<<"flight metadata checks="<<checks-previousChecks<<"\n";
    DecisionSnapshot s;s.now=1000000;s.generation=2;s.remainingIp=100000;s.hasFrame=true;s.frame={10,9,2,900000,2500,false,false};
    auto c=ActionCandidates(s);check(c.size()==7);check(c[0].eligible&&c[1].eligible&&c[3].eligible);
    check(c[1].ip==2716&&c[3].ip==3996);check(!c[5].eligible&&c[5].reason=="not_in_send_cache");
    s.frame.offered=true;s.missing={0,2};c=ActionCandidates(s);check(!c[1].eligible&&c[5].eligible&&c[5].ip==1444);
    s.missing={2,2};check(ActionCandidates(s)[5].reason=="duplicate_chunk_request");
    s.missing={3};check(ActionCandidates(s)[5].reason=="chunk_unavailable");
    s.missing={1};s.repairRequests=2;check(ActionCandidates(s)[5].reason=="repair_request_limit");
    s.repairRequests=0;s.remainingIp=1271;check(ActionCandidates(s)[5].reason=="byte_budget_insufficient");
    s.remainingIp=1272;check(ActionCandidates(s)[5].eligible);
    s.generation=3;check(ActionCandidates(s)[5].reason=="generation_changed");s.generation=2;
    s.now=1100000;check(ActionCandidates(s)[5].reason=="frame_expired");s.now=1099999;check(ActionCandidates(s)[5].eligible);
    s.now=899999;check(ActionCandidates(s)[5].reason=="future_capture");s.now=1000000;
    s.hasFrame=false;check(ActionCandidates(s)[1].reason=="frame_unavailable");check(ActionCandidates(s)[0].eligible);
    s.refreshWanted=true;check(ActionCandidates(s)[6].eligible);
    s.refreshPending=true;check(ActionCandidates(s)[6].reason=="idr_pending");s.refreshPending=false;
    s.lastRefresh=500001;check(ActionCandidates(s)[6].reason=="idr_cooldown");s.lastRefresh=500000;check(ActionCandidates(s)[6].eligible);
    s.lastRefresh=1000001;check(ActionCandidates(s)[6].reason=="future_request");
    RefreshArbiter refresh;refresh.Want(true);check(refresh.Wanted());refresh.Issued(1000000,45);
    check(refresh.Pending());check(!refresh.Output(true,44));check(!refresh.Output(false,45));check(refresh.Output(true,46));check(!refresh.Pending());
    s.hasFrame=true;s.frame.offered=false;s.frame.bytes=1200;s.remainingIp=100000;
    check(ActionCandidates(s)[2].reason=="no_xor_group");
    s.frame.bytes=1201;check(ActionCandidates(s)[3].ip==2625);
    // Independently sum actual data datagram lengths and full XOR groups.
    for(uint64_t bytes=1;bytes<8000;bytes+=37)for(uint16_t group:{2,4,8}){
        uint64_t expected=0;std::vector<uint64_t> sizes;
        for(uint64_t remaining=bytes;remaining;){auto k=std::min<uint64_t>(1200,remaining);sizes.push_back(k);expected+=k+72;remaining-=k;}
        for(size_t i=0;i<sizes.size();i+=group){auto end=std::min(sizes.size(),i+group);if(end-i>1)expected+=*std::max_element(sizes.begin()+i,sizes.begin()+end)+80;}
        check(expected==ActionDataIp(bytes)+ActionParityIp(bytes,group));
    }
    IpBudgetConfig config;config.total={1000000,5000,1500};config.up=config.total;config.down=config.total;IpBudget budget(config);
    check(budget.Admit(0,true,1272)=="allowed");check(budget.Admit(0,false,240)=="total_byte_limit");
    check(budget.Admit(0,false,116)=="allowed");check(budget.Used(0)==1388);
    std::cout<<"{\"passed\":true,\"checks\":"<<checks<<"}\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what();return 1;}}

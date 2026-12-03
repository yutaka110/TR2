// Actual receiver with an injected monotonic clock; no video/cohort runs.
void deltaPassiveTests(){
    const int before=checks;
    using E=FrameReassembler::CommonEvent;
    auto collect=[](FrameReassembler& r,uint64_t t){return r.CollectRecoveryActions(t,25000,18000,110000,12000,2);};
    for(bool on:{false,true})for(uint64_t at:{1177999ull,1178000ull,1178001ull,1189999ull,1190000ull,1190001ull}){
        FrameReassembler r;uint64_t now=1120000;E last;int entered=0;
        r.SetComparisonCommon(true,[&](const E& e){last=e;if(std::string(e.event)=="delta_passive_enter")++entered;},[&]{return now;});
        r.SetH264DeltaPassiveCompletion(on);push(r,0,now);push(r,1,now);
        now=at;auto a=collect(r,now);
        const bool expired=now>=1190000||(!on&&now>=1178000);
        check(a.expiredFrameCount==unsigned(expired),"OFF/ON expiry boundary");
        check(entered==int(on&&now>=1178000&&now<1190000),"passive entry boundary");
        if(now>=1178000)check(a.nackAckInfos.empty(),"NACK escaped cutoff");
        auto p=packet(2);FrameAckInfo ack;auto f=r.PushPacketWithAckInfo(p.data(),p.size(),now,&ack);
        check(bool(f)==!expired,"passive completion boundary");
        check(last.reservedBytes==0,"terminal leaked reservation");
        if(f)check(ack.valid&&!ack.missingChunkCount&&r.ApproveMissingAck(ack,now,12000),"complete ACK blocked");
        r.Clear();check(last.frames==0&&last.reservedBytes==0,"clear leaked passive state");
    }
    // Both dispatch paths must reject an old candidate after crossing the cutoff.
    for(int gate=0;gate<2;++gate){FrameReassembler r;uint64_t now=1120000;int entered=0;
        r.SetComparisonCommon(true,[&](const E& e){if(std::string(e.event)=="delta_passive_enter")++entered;},[&]{return now;});
        r.SetH264DeltaPassiveCompletion(true);auto p=packet(0);FrameAckInfo ack,out;
        r.PushPacketWithAckInfo(p.data(),p.size(),now,&ack);now=1177999;
        check(r.ApproveMissingAck(ack,now,12000),"request rejected before cutoff");
        now=1178000;
        check(!(gate?r.RefreshNackAckInfo(ack,1120000,12000,out):r.ApproveMissingAck(ack,1120000,12000)),"stale preflight clock");
        check(entered==1&&collect(r,now).expiredFrameCount==0,"preflight entry retired frame");
        now=1178001;check(!r.ApproveMissingAck(ack,now,0),"passive latch restarted request");
        check(!r.RefreshNackAckInfo(ack,now,0,out)&&entered==1,"passive entry duplicated");
        now=1190000;auto a=collect(r,now);check(a.expiredFrameCount==1&&a.expiredAfterNackCount==0,"entry consumed retry or failed hard expiry");
    }
    // Existing too-late prediction can stop requests before the 178 ms boundary.
    for(bool on:{false,true}){FrameReassembler r;uint64_t now=1120000;int entered=0;std::string reason;
        r.SetComparisonCommon(true,[&](const E& e){if(std::string(e.event)=="delta_passive_enter"){++entered;reason=e.outcome;}},[&]{return now;});
        r.SetH264DeltaPassiveCompletion(on);auto p=commonPacket(0,1,7);FrameAckInfo ack,out;
        r.PushPacketWithAckInfo(p.data(),p.size(),now,&ack);now=1177000;auto a=collect(r,now);
        check(a.expiredFrameCount==unsigned(!on)&&a.nackAckInfos.empty(),"too-late branch not split");
        check(entered==int(on)&&(!on||reason=="predicted_too_late"),"too-late reason");
        if(on){
            for(unsigned i=1;i<6;++i){p=commonPacket(1,1,7);WriteU16BE(p.data()+20,static_cast<uint16_t>(i));r.PushPacketWithAckInfo(p.data(),p.size(),now,&ack);}
            check(ack.missingChunkCount==1,"shrunk missing fixture");
            check(!r.ApproveMissingAck(ack,now,0)&&!r.RefreshNackAckInfo(ack,now,0,out),"shrunk missing count restarted request");
            a=collect(r,now);check(a.nackAckInfos.empty()&&a.expiredFrameCount==0&&entered==1,"timer lost passive latch");
        }
    }
    // Unknown capture and IDR keep their existing policies in both arms.
    for(bool on:{false,true})for(bool key:{false,true}){FrameReassembler r;uint64_t now=1120000;int entered=0;
        r.SetComparisonCommon(true,[&](const E& e){if(std::string(e.event)=="delta_passive_enter")++entered;},[&]{return now;});
        r.SetH264DeltaPassiveCompletion(on);r.SetH264IdrPassiveCompletion(true);r.SetH264RequireCaptureForMissingAck(true);
        push(r,key?0:1,now,key);now=key?1178000:1188000;auto a=collect(r,now);
        check(entered==0&&a.nackAckInfos.empty()&&a.expiredFrameCount==unsigned(!key),"unknown/IDR policy changed");
        if(key){push(r,1,now,true);auto p=packet(2,true);check(r.PushPacket(p.data(),p.size(),now).has_value(),"IDR completion changed");}
    }
    // Already sent repair/FEC can complete while requests are stopped.
    for(bool fec:{false,true}){FrameReassembler r;uint64_t now=1120000;E last;
        r.SetComparisonCommon(true,[&](const E& e){last=e;},[&]{return now;});r.SetH264DeltaPassiveCompletion(true);
        push(r,0,now);push(r,1,now);now=1178000;collect(r,now);now=1189999;
        auto p=fec?commonParity():packet(2);if(!fec)WriteU32BE(p.data()+36,ReadU32BE(p.data()+36)|PacketFlag_Retransmit);
        FrameAckInfo ack;check(r.PushPacketWithAckInfo(p.data(),p.size(),now,&ack).has_value(),"in-flight repair/FEC rejected");
        check(ack.valid&&!ack.missingChunkCount&&last.reservedBytes==0,"repair/FEC completion accounting");
    }
    // Waiting uses the same shared frame cap; it neither evicts nor charges duplicates.
    {FrameReassembler r;uint64_t now=1120000;E last;
        r.SetComparisonCommon(true,[&](const E& e){last=e;},[&]{return now;});r.SetH264DeltaPassiveCompletion(true);
        for(unsigned id=1;id<=16;++id){auto p=commonPacket(0,id);r.PushPacket(p.data(),p.size(),now);}
        now=1178000;check(collect(r,now).expiredFrameCount==0,"capacity wait prematurely retired");
        auto p=commonPacket(0,17);r.PushPacket(p.data(),p.size(),now);check(last.frames==16&&last.reservedBytes==115200&&std::string(last.outcome)=="frame_capacity","passive frame cap");
        p=commonPacket(0,1);r.PushPacket(p.data(),p.size(),now);check(last.reservedBytes==115200,"passive duplicate charged");
        now=1190000;check(collect(r,now).expiredFrameCount==16&&last.reservedBytes==0,"passive capacity not released");r.Clear();
    }
    {reach::FoundationConfig c;c.stage="robot_video";c.task="T2";c.durationUs=1000000;c.physicsHz=100;c.cameraHz=30;c.controlHz=20;c.maxCatchupSteps=8;
        auto q=reach::FoundationConfig::Parse(c.EffectiveJson());check(!q.deltaPassiveCompletion&&!q.receiverDeltaConfigured,"delta default changed");
        check(q.EffectiveJson().find("delta_passive_completion")==std::string::npos,"omitted delta became explicit");
        c.receiverDeltaConfigured=true;c.receiverCommonConfigured=true;
        for(bool on:{false,true}){c.deltaPassiveCompletion=on;c.receiverComparisonCommon=true;q=reach::FoundationConfig::Parse(c.EffectiveJson());
            check(q.receiverDeltaConfigured&&q.deltaPassiveCompletion==on,"delta OFF/ON roundtrip");
            c.receiverComparisonCommon=false;bool bad=false;try{reach::FoundationConfig::Parse(c.EffectiveJson());}catch(...){bad=true;}check(bad,"explicit arm without common accepted");}
        c.receiverComparisonCommon=true;
        for(const auto* bad:{"1","\"true\"","null"}){auto j=c.EffectiveJson();const std::string needle="\"delta_passive_completion\":true";
            j.replace(j.find(needle),needle.size(),std::string("\"delta_passive_completion\":")+bad);bool rejected=false;try{reach::FoundationConfig::Parse(j);}catch(...){rejected=true;}check(rejected,"nonboolean delta accepted");}
        c.stage="foundation";bool bad=false;try{reach::FoundationConfig::Parse(c.EffectiveJson());}catch(...){bad=true;}check(bad,"delta accepted without video");
    }
    std::cout<<"{\"delta_passive_checks\":"<<checks-before<<"}\n";
}

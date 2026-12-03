// Included by test_reach_sender_control.cpp: tests the actual C++ receiver/pacer.
std::vector<uint8_t> commonPacket(unsigned index,uint32_t id=1,uint16_t count=3){
    auto p=packet(index);WriteU32BE(p.data()+16,id);WriteU16BE(p.data()+22,count);
    if(index==0)WriteU32BE(p.data()+kRnvpHeaderV1Size+4,id);
    return p;
}
std::vector<uint8_t> commonParity(){
    auto a=packet(0),b=packet(1),c=packet(2);
    std::vector<uint8_t> p(kRnvpHeaderV1Size+kFecPayloadHeaderSize+1200);
    RnvpHeaderV1 h{};DecodeRnvpHeaderV1(a.data(),a.size(),h);h.packetType=uint8_t(PacketType::Fec);h.sequence=4;h.payloadSize=1208;
    EncodeRnvpHeaderV1(p.data(),h);EncodeFecPayloadHeader(p.data()+kRnvpHeaderV1Size,{2456,1200,3});
    for(const auto* src:{&a,&b,&c})for(size_t i=kRnvpHeaderV1Size;i<src->size();++i)p[kRnvpHeaderV1Size+kFecPayloadHeaderSize+i-kRnvpHeaderV1Size]^=(*src)[i];
    return p;
}
void receiverCommonTests(const std::filesystem::path& out){
    const int before=checks;
    using E=FrameReassembler::CommonEvent;
    for(bool key:{false,true})for(uint64_t now:{1189999ull,1190000ull,1190001ull}){
        FrameReassembler r;uint64_t clock=1120000;std::vector<E> e;
        r.SetComparisonCommon(true,[&](const E& x){e.push_back(x);},[&]{return clock;});r.SetH264CaptureRecoveryWindowUs(190000);
        push(r,0,1120000,key);push(r,1,1120000,key);clock=now;auto p=packet(2,key);FrameAckInfo ack;
        const auto f=r.PushPacketWithAckInfo(p.data(),p.size(),1180000,&ack);
        check(f.has_value()==(now<1190000),"common hard deadline boundary");
        check(e.back().recvReturnUs==1180000&&e.back().applyBeginUs==now,"receive/apply clocks conflated");
        check(e.back().reservedBytes==0,"terminal reservation leaked");
        if(f)check(e.back().publishCheckUs==now&&ack.valid,"publication clock/complete ACK");
        else check(!ack.valid,"expired completion ACK escaped");
        r.Clear();check(e.back().frames==0&&e.back().reservedBytes==0,"end zero");
        if(!key&&now==1189999){
            std::filesystem::create_directories(out);std::ofstream log(out/"receiver_common.csv");
            log<<"event,outcome,stream_id,frame_id,sequence,chunk_index,chunk_count,fec,flags,packet_bytes,recv_return_us,apply_begin_us,event_us,publish_check_us,deadline_us,capture_known,pending_frames,reserved_bytes,peak_reserved_bytes,payload_bytes,payload_capacity,metadata_bytes,au_capacity,tombstones\n";
            for(const auto& x:e)log<<x.event<<','<<x.outcome<<','<<x.streamId<<','<<x.frameId<<','<<x.sequence<<','<<x.chunkIndex<<','<<x.chunkCount<<','<<x.fec<<','<<x.flags<<','<<x.packetBytes<<','<<x.recvReturnUs<<','<<x.applyBeginUs<<','<<x.eventUs<<','<<x.publishCheckUs<<','<<x.deadlineUs<<','<<x.captureKnown<<','<<x.frames<<','<<x.reservedBytes<<','<<x.peakReservedBytes<<','<<x.payloadBytes<<','<<x.payloadCapacity<<','<<x.metadataBytes<<','<<x.auCapacity<<','<<x.tombstones<<'\n';
        }
    }
    {FrameReassembler r;uint64_t now=1189000;std::vector<E> e;
     r.SetComparisonCommon(true,[&](const E& x){e.push_back(x);if(std::string(x.event)=="au_built")now=1190000;},[&]{return now;});
     push(r,0,1188000);push(r,1,1188000);auto p=packet(2);FrameAckInfo ack;
     check(!r.PushPacketWithAckInfo(p.data(),p.size(),1188000,&ack)&&!ack.valid,"assembly crossed publication deadline");
     check(std::string(e.back().outcome)=="publication_deadline","publication rejection reason");}
    {FrameReassembler r;uint64_t now=1195000;std::vector<E> e;
     r.SetComparisonCommon(true,[&](const E& x){e.push_back(x);},[&]{return now;});
     push(r,1,1194000);check(e.back().deadlineUs==1200000&&!e.back().captureKnown,"provisional deadline incorrect");
     push(r,0,1194000);check(e.back().deadlineUs==1190000&&e.back().captureKnown&&e.back().reservedBytes==0,"late chunk zero failed to tighten/expire");}
    for(bool late:{false,true}){FrameReassembler r;uint64_t now=1120000;std::vector<E> e;
     r.SetComparisonCommon(true,[&](const E& x){e.push_back(x);},[&]{return now;});
     push(r,1,1120000);push(r,2,1120000);auto p=commonParity();now=late?1190000:1189999;
     const auto result=r.PushPacket(p.data(),p.size(),1180000);
     check(bool(result)==!late,"FEC recovered chunk zero deadline");check(e.back().reservedBytes==0,"FEC completion release");}
    {FrameReassembler r;uint64_t now=1120000;std::vector<E> e;
     r.SetComparisonCommon(true,[&](const E& x){e.push_back(x);},[&]{return now;});
     for(unsigned id=1;id<=17;++id){auto p=commonPacket(1,id);r.PushPacket(p.data(),p.size(),now);}
     check(e.back().frames==16&&e.back().reservedBytes==16*7200&&std::string(e.back().outcome)=="frame_capacity","frame cap failed");
     auto p=commonPacket(1,17);r.PushPacket(p.data(),p.size(),now);check(std::string(e.back().outcome)=="terminal_history","capacity rejection resurrected");
     p=commonPacket(1,1);r.PushPacket(p.data(),p.size(),now);check(e.back().reservedBytes==16*7200&&std::string(e.back().outcome)=="duplicate","duplicate charged");
     r.Clear();check(e.back().reservedBytes==0&&e.back().frames==0,"clear leak");
     r.PushPacket(p.data(),p.size(),now);check(e.back().frames==1,"clear failed to reset history");r.Clear();}
    {FrameReassembler r;uint64_t now=1120000;std::vector<E> e;
     r.SetComparisonCommon(true,[&](const E& x){e.push_back(x);},[&]{return now;});
     for(unsigned id=1;id<=5;++id){auto p=commonPacket(1,id,656);r.PushPacket(p.data(),p.size(),now);}
     auto p=commonPacket(1,6,215);r.PushPacket(p.data(),p.size(),now);
     check(e.back().reservedBytes==8388000,"reservation near 8MiB boundary");
     p=commonPacket(1,7,2);r.PushPacket(p.data(),p.size(),now);
     check(e.back().frames==6&&e.back().reservedBytes==8388000&&std::string(e.back().outcome)=="byte_capacity","byte cap exceeded");
     r.Clear();check(e.back().reservedBytes==0,"byte capacity release");}
    {FrameReassembler r;uint64_t now=1120000;std::vector<E> e;
     r.SetComparisonCommon(true,[&](const E& x){e.push_back(x);},[&]{return now;});
     auto p=commonPacket(1,1,657);r.PushPacket(p.data(),p.size(),now);check(e.back().frames==0&&e.back().reservedBytes==0,"invalid chunk count allocated");
     p=commonPacket(1,2);r.PushPacket(p.data(),p.size(),now);p=commonPacket(1,2,4);r.PushPacket(p.data(),p.size(),now);
     check(e.back().reservedBytes==0,"mismatch release");r.PushPacket(p.data(),p.size(),now);check(e.back().reservedBytes==0,"mismatch resurrected");}
    {FrameReassembler r;uint64_t now=1120000;std::vector<E> e;
     r.SetComparisonCommon(true,[&](const E& x){e.push_back(x);},[&]{return now;});
     auto p=commonParity();r.PushPacket(p.data(),p.size(),now);const auto cap=e.back().payloadCapacity;
     for(int i=0;i<20;++i){r.PushPacket(p.data(),p.size(),now);check(e.back().payloadCapacity==cap&&e.back().reservedBytes==7200,"FEC duplicate grew memory");}
     // Same start, altered protected count must not allocate a second group.
     WriteU16BE(p.data()+kRnvpHeaderV1Size+6,2);r.PushPacket(p.data(),p.size(),now);check(e.back().payloadCapacity==cap,"FEC alias grew memory");r.Clear();}
    {FrameReassembler r;uint64_t now=1120000;E last;
     r.SetComparisonCommon(true,[&](const E& x){last=x;},[&]{return now;});
     for(unsigned id=1;id<=4110;++id){auto p=commonPacket(1,id,657);r.PushPacket(p.data(),p.size(),now);}
     check(last.tombstones==4096,"history bound exceeded");
     auto p=commonPacket(1,5000);r.PushPacket(p.data(),p.size(),now);check(std::string(last.outcome)=="history_capacity"&&last.frames==0,"history saturation not fail closed");
     now+=190000;WriteU64BE(p.data()+24,now);r.PushPacket(p.data(),p.size(),now);check(last.frames==1,"history saturation did not expire");r.Clear();}
    {FrameReassembler r;uint64_t now=1120000;E last;
     r.SetH264CaptureRecoveryWindowUs(190000);r.SetComparisonCommon(true,[&](const E& x){last=x;},[&]{return now;});
     push(r,0,now);now=1190000;tick(r,1120000);check(last.reservedBytes==0,"timer used stale clock or leaked reservation");r.Clear();}
    // Hold the real frame lock in an observer, then advance time before second packet obtains it.
    {FrameReassembler r;std::atomic<uint64_t> now=1120000;std::mutex m;std::condition_variable cv;bool locked=false,release=false;E last;
     r.SetComparisonCommon(true,[&](const E& e){last=e;if(std::string(e.event)=="reserve"){
         std::unique_lock l(m);locked=true;cv.notify_all();cv.wait(l,[&]{return release;});}},[&]{return now.load();});
     std::thread first([&]{push(r,0,1120000);});{std::unique_lock l(m);cv.wait(l,[&]{return locked;});}
     std::thread second([&]{push(r,1,1180000);});now=1190000;{std::lock_guard l(m);release=true;}cv.notify_all();first.join();second.join();
     check(last.applyBeginUs==1190000&&last.reservedBytes==0,"lock wait bypassed fresh clock");r.Clear();}
    {reach::FoundationConfig c;c.stage="robot_video";c.task="T2";c.durationUs=1000000;c.physicsHz=100;c.cameraHz=30;c.controlHz=20;c.maxCatchupSteps=8;
     check(!reach::FoundationConfig::Parse(c.EffectiveJson()).receiverComparisonCommon,"common default changed");c.receiverCommonConfigured=true;
     for(bool on:{false,true}){c.receiverComparisonCommon=on;const auto q=reach::FoundationConfig::Parse(c.EffectiveJson());check(q.receiverCommonConfigured&&q.receiverComparisonCommon==on,"common config roundtrip");}
     for(const auto* bad:{"1","\"true\""}){auto j=c.EffectiveJson();const auto at=j.find("\"common_v1\":true");j.replace(at,16,std::string("\"common_v1\":")+bad);bool rejected=false;try{reach::FoundationConfig::Parse(j);}catch(...){rejected=true;}check(rejected,"nonboolean common accepted");}}
    std::cout<<"{\"receiver_common_checks\":"<<checks-before<<"}\n";
}
void pacerOutcomeTests(const std::filesystem::path& out){
    const int before=checks;std::vector<PacketPacer::Event> e;
    {PacketPacer p;p.SetOutcomeObserver([&](const auto& x){e.push_back(x);});p.SetTargetBitrateBps(100000000);p.SetPacketSpacingRateBps(100000);
     std::atomic<int> sent=0;p.Start([&](std::vector<uint8_t>&&,const char*){++sent;});
     p.EnqueuePacket(std::vector<uint8_t>(60000),"anchor",PacketPacingPriority::Normal,0);
     auto end=clockUs()+1000000;while(!sent&&clockUs()<end)std::this_thread::sleep_for(std::chrono::milliseconds(1));check(sent==1,"pacer anchor missing");
     for(int i=0;i<520;++i)p.EnqueuePacket(packet(1),"overflow",PacketPacingPriority::Normal,clockUs()+10000000);
     p.Stop();}
    std::map<uint64_t,int> enters,exits;int overflow=0,shutdown=0;
    for(auto x:e){if(std::string(x.kind)=="enqueue")++enters[x.enqueueOrder];else ++exits[x.enqueueOrder];
        if(std::string(x.kind)=="drop_queue_full")++overflow;if(std::string(x.kind)=="drop_shutdown")++shutdown;}
    check(enters.size()==521&&overflow==8&&shutdown==512,"pacer terminal reason counts");
    for(auto [id,n]:enters)check(n==1&&exits[id]==1,"pacer terminal conservation");
    {std::ofstream log(out/"pacer_outcomes.csv");
     log<<"event,event_us,enqueue_order,enqueue_us,deadline_us,stream_id,frame_id,sequence,chunk_index,packet_type,ip_bytes,queued_packets\n";
     for(const auto& x:e)log<<x.kind<<','<<x.nowUs<<','<<x.enqueueOrder<<','<<x.enqueueUs<<','<<x.dueUs<<','<<x.streamId<<','<<x.frameId<<','<<x.sequence<<','<<x.chunkIndex<<','<<unsigned(x.packetType)<<','<<x.ipBytes<<','<<x.queued<<'\n';}
    for(const auto* reason:{"drop_expired","drop_credit_deadline","drop_cancelled","drop_disabled","drop_reset"}){
        e.clear();PacketPacer p;p.SetOutcomeObserver([&](const auto& x){e.push_back(x);});p.SetTargetBitrateBps(100000);
        const std::string kind=reason;
        if(kind=="drop_cancelled")p.SetDropCallback([](const auto&,const char*){return true;});
        p.Start([](std::vector<uint8_t>&&,const char*){});
        auto deadline=kind=="drop_expired"?clockUs()-1:kind=="drop_credit_deadline"?clockUs()+100000:0;
        p.EnqueuePacket(std::vector<uint8_t>(60000),"reason",PacketPacingPriority::Normal,deadline);
        if(kind=="drop_disabled")p.SetEnabled(false);else if(kind=="drop_reset")p.ResetStats();
        else {auto end=clockUs()+500000;while(p.GetStats().queuedPackets&&clockUs()<end)std::this_thread::sleep_for(std::chrono::milliseconds(1));}
        p.Stop();check(e.size()==2&&std::string(e.back().kind)==kind,"pacer drop reason not recorded");
    }
    std::cout<<"{\"pacer_outcome_checks\":"<<checks-before<<"}\n";
}

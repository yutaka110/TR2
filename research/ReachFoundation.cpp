#define NOMINMAX
#include "ReachFoundation.h"
#include "ReachJson.h"
#include <Windows.h>
#include <bcrypt.h>
#include <objbase.h>
#include <chrono>
#include <cmath>
#include <iomanip>
#include <set>
#include <sstream>
#include <stdexcept>
#include <vector>
#pragma comment(lib, "bcrypt.lib")
#pragma comment(lib, "ole32.lib")

namespace reach {
namespace {
void Keys(const Json& object, std::initializer_list<const char*> expected) {
    std::set<std::string> allowed;
    for(auto key:expected) allowed.insert(key);
    for(const auto& [key,value]:object.ObjectValue())
        if(!allowed.count(key)) throw std::runtime_error("unknown config key: " + key);
    for(const auto& key:allowed) object.At(key);
}
double Number(const Json& obj, const char* key, double lo, double hi, bool integer = false) {
    const double value=obj.At(key).NumberValue();
    if(value<lo||value>hi||(integer&&std::floor(value)!=value))
        throw std::runtime_error(std::string("out of range config key: ")+key);
    return value;
}
void WriteFile(const std::filesystem::path& path, const std::string& text) {
    std::ofstream file(path, std::ios::binary|std::ios::trunc);
    file.exceptions(std::ios::badbit|std::ios::failbit);
    file.write(text.data(),static_cast<std::streamsize>(text.size())); file.close();
}
std::string UtcNow() {
    SYSTEMTIME value{}; GetSystemTime(&value);
    char result[40]{};
    sprintf_s(result,"%04u-%02u-%02uT%02u:%02u:%02u.%03uZ",value.wYear,value.wMonth,value.wDay,
              value.wHour,value.wMinute,value.wSecond,value.wMilliseconds);
    return result;
}
std::string NewId() {
    GUID guid{}; if(FAILED(CoCreateGuid(&guid))) throw std::runtime_error("session GUID creation failed");
    wchar_t text[40]{}; StringFromGUID2(guid,text,40);
    std::wstring w(text);
    std::string result;
    for(size_t i=1;i+1<w.size();++i) result+=static_cast<char>(w[i]); // GUID text is ASCII.
    return result;
}
}
std::string PathUtf8(const std::filesystem::path& path) {
    const auto value=path.u8string(); return std::string(value.begin(),value.end());
}
std::string ReadFile(const std::filesystem::path& path, uint64_t maxBytes) {
    std::ifstream file(path,std::ios::binary|std::ios::ate);
    if(!file) throw std::runtime_error("cannot read file: " + PathUtf8(path));
    const auto size=file.tellg();
    if(size<0||static_cast<uint64_t>(size)>maxBytes) throw std::runtime_error("file size exceeds limit: " + PathUtf8(path));
    std::string result(static_cast<size_t>(size),'\0'); file.seekg(0);
    if(!result.empty()&&!file.read(result.data(),static_cast<std::streamsize>(result.size()))) throw std::runtime_error("file read failed");
    return result;
}
FoundationConfig FoundationConfig::Parse(const std::string& text) {
    auto root=ParseJson(text);
    const auto stage=root.At("stage").StringValue();
    FoundationConfig config;
    // The common comparison foundation is opt-in and identical in future OFF/ON arms.
    if(root.ObjectValue().count("receiver_comparison")){
        if(stage=="foundation")throw std::runtime_error("receiver comparison requires video stage");
        const auto& v=root.At("receiver_comparison");Keys(v,{"common_v1"});
        const auto* enabled=std::get_if<bool>(&v.At("common_v1").value);
        if(!enabled)throw std::runtime_error("common_v1 must be boolean");
        config.receiverCommonConfigured=true;config.receiverComparisonCommon=*enabled;
        std::get<Json::Object>(root.value).erase("receiver_comparison");
    }
    // Validate the optional block independently, then validate all original keys.
    if(root.ObjectValue().count("receiver_recovery")){
        if(stage=="foundation")throw std::runtime_error("receiver recovery requires video stage");
        auto recovery=root.At("receiver_recovery");
        if(recovery.ObjectValue().count("delta_passive_completion")){
            const auto* enabled=std::get_if<bool>(&recovery.At("delta_passive_completion").value);
            if(!enabled)throw std::runtime_error("delta_passive_completion must be boolean");
            if(!config.receiverComparisonCommon)throw std::runtime_error("explicit delta OFF/ON requires receiver_comparison.common_v1=true");
            config.receiverDeltaConfigured=true;config.deltaPassiveCompletion=*enabled;
            std::get<Json::Object>(recovery.value).erase("delta_passive_completion");
        }
        if(recovery.ObjectValue().count("require_capture_for_missing_ack")){
            const auto* required=std::get_if<bool>(&recovery.At("require_capture_for_missing_ack").value);
            if(!required)throw std::runtime_error("require_capture_for_missing_ack must be boolean");
            config.receiverCaptureRequiredConfigured=true;config.receiverRequireCapture=*required;
            std::get<Json::Object>(recovery.value).erase("require_capture_for_missing_ack");
        }
        config.receiverGapConfigured=recovery.ObjectValue().count("decode_gap_wait_us")!=0;
        if(config.receiverGapConfigured){
            Keys(recovery,{"idr_passive_completion","decode_gap_wait_us"});
            config.receiverGapWaitUs=static_cast<uint64_t>(Number(recovery,"decode_gap_wait_us",20000,80000,true));
            if(config.receiverGapWaitUs!=20000&&config.receiverGapWaitUs!=80000)throw std::runtime_error("decode gap comparison must be 20000 or 80000 us");
        }else Keys(recovery,{"idr_passive_completion"});
        const auto* enabled=std::get_if<bool>(&recovery.At("idr_passive_completion").value);
        if(!enabled)throw std::runtime_error("idr_passive_completion must be boolean");
        config.receiverRecoveryConfigured=true;config.idrPassiveCompletion=*enabled;
        std::get<Json::Object>(root.value).erase("receiver_recovery");
    }
    if(root.ObjectValue().count("sender_pacing")){
        if(stage!="command_udp"||!root.ObjectValue().count("baseline"))throw std::runtime_error("sender pacing requires budgeted baseline/action sender");
        const auto& pacing=root.At("sender_pacing");Keys(pacing,{"packet_spacing_rate_bps"});
        const auto rate=static_cast<uint32_t>(Number(pacing,"packet_spacing_rate_bps",0,10000000,true));
        if(rate&&rate<100000)throw std::runtime_error("packet spacing rate must be zero or 100000..10000000");
        config.senderSpacingConfigured=true;config.senderSpacingRateBps=rate;
        std::get<Json::Object>(root.value).erase("sender_pacing");
    }
    if(root.ObjectValue().count("sender_control")){
        const auto& v=root.At("sender_control");
        if(v.ObjectValue().count("validate_feedback")||v.ObjectValue().count("conditional_transition")){
            Keys(v,{"congestion_control","idr_transition_guard","validate_feedback","conditional_transition"});
            const auto* verified=std::get_if<bool>(&v.At("validate_feedback").value);
            const auto* conditional=std::get_if<bool>(&v.At("conditional_transition").value);
            if(!verified||!conditional)throw std::runtime_error("sender evidence flags must be boolean");
            config.senderEvidenceConfigured=true;config.senderValidateFeedback=*verified;config.senderConditionalTransition=*conditional;
        }else Keys(v,{"congestion_control","idr_transition_guard"});
        const auto* a=std::get_if<bool>(&v.At("congestion_control").value);
        const auto* b=std::get_if<bool>(&v.At("idr_transition_guard").value);
        if(!a||!b)throw std::runtime_error("sender control flags must be boolean");
        if(stage!="command_udp"||!root.ObjectValue().count("baseline")||root.At("baseline").At("mode").StringValue()!="G4-04"||config.senderSpacingRateBps<1000000)
            throw std::runtime_error("sender control requires G4-04 and spacing >=1 Mbps");
        config.senderControlConfigured=true;config.senderCongestion=*a;config.senderTransition=*b;
        if((config.senderValidateFeedback&&!*a)||(config.senderConditionalTransition&&!*b))throw std::runtime_error("evidence option requires corresponding control");
        std::get<Json::Object>(root.value).erase("sender_control");
    }
    if(root.ObjectValue().count("sender_recovery")){
        const auto& v=root.At("sender_recovery");Keys(v,{"floor_recheck"});
        const auto* flag=std::get_if<bool>(&v.At("floor_recheck").value);
        if(!flag||!config.senderCongestion||!config.senderValidateFeedback)throw std::runtime_error("sender recovery requires boolean flag, congestion control and verified feedback");
        config.senderRecoveryConfigured=true;config.senderFloorRecheck=*flag;
        std::get<Json::Object>(root.value).erase("sender_recovery");
    }
    if(root.ObjectValue().count("sender_lifetime")){
        const auto& v=root.At("sender_lifetime");Keys(v,{"retain_inflight"});
        const auto* flag=std::get_if<bool>(&v.At("retain_inflight").value);
        if(!flag||!config.senderControlConfigured)throw std::runtime_error("sender lifetime requires boolean flag and paced G4-04 sender control");
        config.senderLifetimeConfigured=true;config.senderRetainInflight=*flag;
        std::get<Json::Object>(root.value).erase("sender_lifetime");
    }
    const bool bounded=root.ObjectValue().count("link_model")!=0;
    const bool budgeted=root.ObjectValue().count("ip_budget")!=0;
    const bool stateFeedback=root.ObjectValue().count("state_feedback")!=0;
    const bool baseline=root.ObjectValue().count("baseline")!=0;
    if(baseline){
        if(stage!="command_udp"||!bounded||!budgeted||!stateFeedback)throw std::runtime_error("baseline requires command UDP, bounded link, common budget and state feedback");
        const auto* enabled=std::get_if<bool>(&root.At("state_feedback").value);if(!enabled||!*enabled)throw std::runtime_error("state_feedback must be true");
        Keys(root,{"schema_version","stage","task","seed","duration_s","tick_rates_hz","max_catchup_steps","world","encoder","command_link","link_model","ip_budget","state_feedback","baseline"});
    }
    else if(stateFeedback){
        if(stage!="command_udp"||!bounded||!budgeted)throw std::runtime_error("state feedback requires command UDP, bounded link and common budget");
        const auto* enabled=std::get_if<bool>(&root.At("state_feedback").value);if(!enabled||!*enabled)throw std::runtime_error("state_feedback must be true or omitted");
        Keys(root,{"schema_version","stage","task","seed","duration_s","tick_rates_hz","max_catchup_steps","world","encoder","command_link","link_model","ip_budget","state_feedback"});
    }
    else if(stage=="command_udp"&&bounded&&budgeted) Keys(root,{"schema_version","stage","task","seed","duration_s","tick_rates_hz","max_catchup_steps","world","encoder","command_link","link_model","ip_budget"});
    else if(stage=="command_udp"&&bounded) Keys(root,{"schema_version","stage","task","seed","duration_s","tick_rates_hz","max_catchup_steps","world","encoder","command_link","link_model"});
    else if(stage=="command_udp") Keys(root,{"schema_version","stage","task","seed","duration_s","tick_rates_hz","max_catchup_steps","world","encoder","command_link"});
    else if(stage=="robot_video"||stage=="visual_control") Keys(root,{"schema_version","stage","task","seed","duration_s","tick_rates_hz","max_catchup_steps","world","encoder"});
    else Keys(root,{"schema_version","stage","task","seed","duration_s","tick_rates_hz","max_catchup_steps"});
    if(Number(root,"schema_version",1,1,true)!=1) throw std::runtime_error("unsupported schema");
    if(stage!="foundation"&&stage!="robot_video"&&stage!="visual_control"&&stage!="command_udp") throw std::runtime_error("unsupported research stage");
    config.boundedLink=bounded;
    config.budgeted=budgeted;
    config.stateFeedback=stateFeedback;
    if(baseline){const auto& b=root.At("baseline");Keys(b,{"mode","lambda"});config.baseline=b.At("mode").StringValue();config.baselineLambda=Number(b,"lambda",0,3);
        if(config.baseline!="B0"&&config.baseline!="B1"&&config.baseline!="B2"&&config.baseline!="B3"&&config.baseline!="G4-01"&&config.baseline!="G4-02"&&config.baseline!="G4-03"&&config.baseline!="G4-04")throw std::runtime_error("unknown baseline mode");
        if((config.baseline=="G4-01"||config.baseline=="G4-02"||config.baseline=="G4-03")&&config.baselineLambda!=.1)throw std::runtime_error("G4 development modes have no tunable lambda");
        if(config.baseline=="B0"&&config.baselineLambda!=.1)throw std::runtime_error("B0 lambda is fixed at 0.1 (unused)");}
    if(budgeted){
        const auto& value=root.At("ip_budget");Keys(value,{"total","uplink","downlink","fec_group_chunks"});
        auto limit=[&](const char* name){const auto& v=value.At(name);Keys(v,{"rate_bps","burst_ip_bytes","max_ip_bytes"});return BudgetLimit{
            static_cast<uint64_t>(Number(v,"rate_bps",0,1000000000,true)),static_cast<uint64_t>(Number(v,"burst_ip_bytes",28,16777216,true)),static_cast<uint64_t>(Number(v,"max_ip_bytes",0,1000000000000.0,true))};};
        config.ipBudget.total=limit("total");config.ipBudget.up=limit("uplink");config.ipBudget.down=limit("downlink");
        config.ipBudget.fecGroup=static_cast<uint16_t>(Number(value,"fec_group_chunks",0,16,true));config.ipBudget.Validate();
        if(baseline&&(config.ipBudget.total.rateBps<100000||config.ipBudget.up.rateBps<100000))throw std::runtime_error("baseline pacing budget must be at least 100 kbps");
    }
    if(bounded){
        const auto& links=root.At("link_model");Keys(links,{"uplink","downlink"});
        auto parseLink=[&](const char* direction){
            const auto& value=links.At(direction);const bool impaired=value.ObjectValue().count("impairment")!=0;
            if(impaired)Keys(value,{"queue_ip_bytes","capacity","impairment"});else Keys(value,{"queue_ip_bytes","capacity"});LinkConfig c;
            c.queueBytes=static_cast<uint64_t>(Number(value,"queue_ip_bytes",28,16777216,true));c.capacity.clear();
            const auto* trace=std::get_if<Json::Array>(&value.At("capacity").value);
            if(!trace)throw std::runtime_error("capacity must be an array");
            for(const auto& point:*trace){Keys(point,{"at_us","bps"});c.capacity.push_back({static_cast<uint64_t>(Number(point,"at_us",0,3600000000,true)),static_cast<uint64_t>(Number(point,"bps",0,1000000000,true))});}
            if(impaired){
                const auto* states=std::get_if<Json::Array>(&value.At("impairment").value);
                if(!states)throw std::runtime_error("impairment must be an array");c.impairment.clear();
                for(const auto& point:*states){
                    Keys(point,{"at_us","drop","delay_us"});const auto* drop=std::get_if<bool>(&point.At("drop").value);
                    if(!drop)throw std::runtime_error("drop must be boolean");
                    c.impairment.push_back({static_cast<uint64_t>(Number(point,"at_us",0,3600000000,true)),*drop,static_cast<uint64_t>(Number(point,"delay_us",0,1000000,true))});
                }
            }
            c.Validate();return c;
        };
        config.uplink=parseLink("uplink");config.downlink=parseLink("downlink");
    }
    config.stage=stage;
    if(stage!="foundation") {
        config.encoder=root.At("encoder").StringValue();
        if(config.encoder!="auto"&&config.encoder!="software") throw std::runtime_error("encoder must be auto or software");
        const auto& world=root.At("world");
        Keys(world,{"initial_y_m","initial_yaw_rad","corridor_width_m"});
        config.initialY=Number(world,"initial_y_m",-0.15,0.15);
        config.initialYaw=Number(world,"initial_yaw_rad",-0.175,0.175);
        config.corridorWidth=Number(world,"corridor_width_m",0.65,0.90);
    }
    if(stage=="command_udp"){
        const auto& link=root.At("command_link");Keys(link,{"scenario"});config.commandScenario=link.At("scenario").StringValue();
        const auto& s=config.commandScenario;
        if(s!="normal"&&s!="duplicate"&&s!="reorder"&&s!="late"&&s!="outage"&&s!="recovery"&&s!="invalid")throw std::runtime_error("unknown command scenario");
        if(bounded&&s!="normal")throw std::runtime_error("capacity model requires normal command scenario; diagnostics are isolated");
    }
    config.task=root.At("task").StringValue();
    if(config.task!="T1"&&config.task!="T2") throw std::runtime_error("task must be T1 or T2");
    config.seed=static_cast<uint32_t>(Number(root,"seed",0,4294967295.0,true));
    config.durationUs=static_cast<uint64_t>(std::llround(Number(root,"duration_s",0.1,3600)*1000000.0));
    const auto& rates=root.At("tick_rates_hz");
    Keys(rates,{"physics","camera","control"});
    config.physicsHz=static_cast<uint32_t>(Number(rates,"physics",1,1000,true));
    config.cameraHz=static_cast<uint32_t>(Number(rates,"camera",1,120,true));
    config.controlHz=static_cast<uint32_t>(Number(rates,"control",1,200,true));
    config.maxCatchupSteps=static_cast<uint32_t>(Number(root,"max_catchup_steps",1,100,true));
    if(config.physicsHz<config.controlHz) throw std::runtime_error("physics rate must be >= control rate");
    if(stage!="foundation"&&(config.physicsHz!=100||config.cameraHz!=30||config.controlHz!=20||config.durationUs>60000000))
        throw std::runtime_error("robot_video requires 100/30/20 Hz and duration <= 60s");
    config.raw=text;
    if(config.senderControlConfigured&&config.senderSpacingRateBps>std::min(config.ipBudget.total.rateBps,config.ipBudget.up.rateBps))throw std::runtime_error("sender control maximum exceeds common budget rate");
    return config;
}
FoundationConfig FoundationConfig::Load(const std::filesystem::path& path) { return Parse(ReadFile(path,4194304)); }
std::string FoundationConfig::EffectiveJson() const {
    std::ostringstream out; out.imbue(std::locale::classic());
    out << "{\"schema_version\":1,\"stage\":" << JsonString(stage) << ",\"task\":" << JsonString(task)
        << ",\"seed\":" << seed << ",\"duration_s\":" << std::fixed << std::setprecision(6) << durationUs/1000000.0
        << ",\"tick_rates_hz\":{\"physics\":" << physicsHz << ",\"camera\":" << cameraHz << ",\"control\":" << controlHz
        << "},\"max_catchup_steps\":" << maxCatchupSteps;
    if(stage!="foundation") out << ",\"encoder\":" << JsonString(encoder) << ",\"world\":{\"initial_y_m\":" << initialY
        << ",\"initial_yaw_rad\":" << initialYaw << ",\"corridor_width_m\":" << corridorWidth << "}";
    if(stage=="command_udp")out<<",\"command_link\":{\"scenario\":"<<JsonString(commandScenario)<<"}";
    if(boundedLink){
        out<<",\"link_model\":{";bool firstDirection=true;
        for(const auto& pair:{std::pair{"uplink",&uplink},std::pair{"downlink",&downlink}}){
            if(!firstDirection)out<<',';firstDirection=false;
            out<<JsonString(pair.first)<<":{\"queue_ip_bytes\":"<<pair.second->queueBytes<<','<<LinkTraceJson(*pair.second).substr(1);
        }out<<'}';
    }
    if(budgeted){
        out<<",\"ip_budget\":{\"fec_group_chunks\":"<<ipBudget.fecGroup;
        for(const auto& p:{std::pair{"total",ipBudget.total},std::pair{"uplink",ipBudget.up},std::pair{"downlink",ipBudget.down}})
            out<<','<<JsonString(p.first)<<":{\"rate_bps\":"<<p.second.rateBps<<",\"burst_ip_bytes\":"<<p.second.burstBytes<<",\"max_ip_bytes\":"<<p.second.maxBytes<<'}';
        out<<'}';
    }
    if(stateFeedback)out<<",\"state_feedback\":true";
    if(receiverCommonConfigured||receiverComparisonCommon)out<<",\"receiver_comparison\":{\"common_v1\":"<<(receiverComparisonCommon?"true":"false")<<"}";
    if(receiverRecoveryConfigured||idrPassiveCompletion||receiverGapConfigured||receiverCaptureRequiredConfigured||receiverDeltaConfigured||deltaPassiveCompletion){
        out<<",\"receiver_recovery\":{\"idr_passive_completion\":"<<(idrPassiveCompletion?"true":"false");
        if(receiverGapConfigured)out<<",\"decode_gap_wait_us\":"<<receiverGapWaitUs;
        if(receiverDeltaConfigured||deltaPassiveCompletion)out<<",\"delta_passive_completion\":"<<(deltaPassiveCompletion?"true":"false");
        if(receiverCaptureRequiredConfigured)out<<",\"require_capture_for_missing_ack\":"<<(receiverRequireCapture?"true":"false");
        out<<'}';
    }
    if(senderSpacingConfigured)out<<",\"sender_pacing\":{\"packet_spacing_rate_bps\":"<<senderSpacingRateBps<<'}';
    if(senderControlConfigured){out<<",\"sender_control\":{\"congestion_control\":"<<(senderCongestion?"true":"false")<<",\"idr_transition_guard\":"<<(senderTransition?"true":"false");
        if(senderEvidenceConfigured)out<<",\"validate_feedback\":"<<(senderValidateFeedback?"true":"false")<<",\"conditional_transition\":"<<(senderConditionalTransition?"true":"false");out<<'}';}
    if(senderRecoveryConfigured)out<<",\"sender_recovery\":{\"floor_recheck\":"<<(senderFloorRecheck?"true":"false")<<'}';
    if(senderLifetimeConfigured)out<<",\"sender_lifetime\":{\"retain_inflight\":"<<(senderRetainInflight?"true":"false")<<'}';
    if(!baseline.empty())out<<",\"baseline\":{\"mode\":"<<JsonString(baseline)<<",\"lambda\":"<<baselineLambda<<'}';
    out << "}\n";
    return out.str();
}
uint64_t MonotonicUs() {
    return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::microseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count());
}
std::string Sha256(const std::string& bytes) {
    if(bytes.size()>ULONG_MAX) throw std::runtime_error("hash input too large");
    BCRYPT_ALG_HANDLE algorithm=nullptr;
    if(BCryptOpenAlgorithmProvider(&algorithm,BCRYPT_SHA256_ALGORITHM,nullptr,0)<0) throw std::runtime_error("SHA256 provider failed");
    unsigned char hash[32]{};
    // The Debug project targets Windows 8, where the BCryptHash one-shot API
    // is not declared. The incremental CNG API produces the same SHA-256 bytes.
    BCRYPT_HASH_HANDLE state=nullptr;
    auto status=BCryptCreateHash(algorithm,&state,nullptr,0,nullptr,0,0);
    if(status>=0)status=BCryptHashData(state,reinterpret_cast<PUCHAR>(const_cast<char*>(bytes.data())),
                                    static_cast<ULONG>(bytes.size()),0);
    if(status>=0)status=BCryptFinishHash(state,hash,32,0);
    if(state)BCryptDestroyHash(state);
    BCryptCloseAlgorithmProvider(algorithm,0);
    if(status<0) throw std::runtime_error("SHA256 calculation failed");
    constexpr char hex[]="0123456789abcdef"; std::string result;
    for(unsigned char b:hash) { result+=hex[b>>4]; result+=hex[b&15]; } return result;
}
PeriodicDeadline::PeriodicDeadline(uint64_t startUs,uint32_t rateHz,uint32_t maxCatchup)
    :startUs_(startUs),rateHz_(rateHz),maxCatchup_(maxCatchup) {
    if(rateHz==0||rateHz>1000||maxCatchup==0) throw std::runtime_error("invalid periodic deadline");
}
uint64_t PeriodicDeadline::NextUs() const { return startUs_+nextIndex_*1000000/rateHz_; }
uint32_t PeriodicDeadline::Poll(uint64_t nowUs) {
    if(nowUs<startUs_) throw std::runtime_error("clock precedes session origin");
    if(startUs_+(nextIndex_+maxCatchup_)*1000000/rateHz_<=nowUs)
        throw std::runtime_error("schedule catchup limit exceeded");
    uint32_t count=0;
    while(NextUs()<=nowUs) {
        ++nextIndex_; ++count;
    }
    return count;
}
ResearchSession::ResearchSession(const FoundationConfig& config,const std::filesystem::path& outputRoot,
                                 const std::filesystem::path& executable,bool headless):id_(NewId()) {
    directory_=std::filesystem::absolute(outputRoot)/id_;
    std::filesystem::create_directories(directory_.parent_path());
    if(!std::filesystem::create_directory(directory_)) throw std::runtime_error("refusing to reuse session directory");
    WriteFile(directory_/"config.input.json",config.raw);
    WriteFile(directory_/"config.effective.json",config.EffectiveJson());
    events_.open(directory_/"events.jsonl",std::ios::binary);
    events_.exceptions(std::ios::badbit|std::ios::failbit);
    startUs_=MonotonicUs();
    Manifest(config,executable,headless);
    // Origin is fixed before startup IO; actual schedule uses a logged later origin.
    Event("session_started",config.stage=="command_udp"?"received-image controller; reverse UDP with robot-side deadline/watchdog":config.stage=="visual_control"?"received-image controller; local diagnostic adapter; no command UDP":config.stage=="foundation"?"foundation only; task and seed are labels":"robot/video validation; scripted commands; no visual controller; seed reserved (deterministic world)");
}
void ResearchSession::Manifest(const FoundationConfig& config,const std::filesystem::path& executable,bool headless) {
    std::ostringstream out;
    out << "{\"schema_version\":1,\"session_id\":" << JsonString(id_) << ",\"started_utc\":" << JsonString(UtcNow())
        << ",\"stage\":" << JsonString(config.stage) << ",\"monotonic_origin_us\":" << startUs_ << ",\"clock\":\"std::chrono::steady_clock\""
        << ",\"timestamp_unit\":\"microseconds\",\"executable\":" << JsonString(PathUtf8(executable))
        << ",\"executable_sha256\":" << JsonString(Sha256(ReadFile(executable,536870912)))
        << ",\"input_config_sha256\":" << JsonString(Sha256(config.raw))
        << ",\"effective_config_sha256\":" << JsonString(Sha256(config.EffectiveJson()))
        << ",\"headless\":" << (headless?"true":"false")
        << ",\"capabilities\":{\"config_validation\":true,\"common_clock\":true,\"lifecycle_log\":true,"
        << "\"world\":" << (config.stage!="foundation"?"true":"false") << ",\"video_transport\":" << (config.stage!="foundation"?"true":"false") << ",\"visual_control\":" << (config.HasVisualControl()?"true":"false") << ",\"command_udp\":"<<(config.stage=="command_udp"?"true":"false")<<",\"capacity_queue_model\":"<<(config.boundedLink?"true":"false")<<"},"
           "\"task_result\":\"not_run\",\"build_configuration\":";
#ifdef _DEBUG
    out << "\"Debug\"";
#else
    out << "\"non-Debug\"";
#endif
    out << ",\"msvc_version\":" << _MSC_VER << "}\n";
    WriteFile(directory_/"manifest.json",out.str());
}
ResearchSession::~ResearchSession() {
    if(!finished_) { try { Finish("incomplete","scope exited before normal finish",0,0,0); } catch(...) {} }
}
void ResearchSession::Event(const std::string& type,const std::string& detail,uint64_t count) {
    std::lock_guard<std::mutex> lock(mutex_);
    const auto now=MonotonicUs();
    events_ << "{\"session_id\":" << JsonString(id_) << ",\"seq\":" << ++sequence_
            << ",\"monotonic_us\":" << now << ",\"elapsed_us\":" << now-startUs_
            << ",\"event\":" << JsonString(type) << ",\"detail\":" << JsonString(detail)
            << ",\"count\":" << count << "}\n";
}
void ResearchSession::Finish(const std::string& status,const std::string& reason,
                             uint64_t physics,uint64_t camera,uint64_t control) {
    if(finished_) return;
    Event("session_finished",status+": "+reason);
    events_.close(); // Persist before publishing the completion marker; propagate IO errors.
    std::ostringstream out;
    out << "{\"session_id\":" << JsonString(id_) << ",\"status\":" << JsonString(status)
        << ",\"reason\":" << JsonString(reason) << ",\"elapsed_us\":" << MonotonicUs()-startUs_
        << ",\"clock_tick_counts\":{\"physics\":" << physics << ",\"camera\":" << camera << ",\"control\":" << control
        << "},\"task_result\":\"not_run\",\"closed_loop_validated\":false}\n";
    const auto temporary=directory_/"summary.tmp";
    WriteFile(temporary,out.str());
    std::filesystem::rename(temporary,directory_/"summary.json");
    finished_=true;
}
}

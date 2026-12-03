#pragma once
#include "../network/DecodeTrace.h"
#include "../network/FrameReassembler.h"
#include <array>
#include <mutex>
#include <string>

namespace reach {
struct LiveStage {
    uint64_t count=0,rejected=0,eventUs=0;
    uint32_t frame=0,stream=0;
    std::string reason="not_started";
};
struct LivePipelineView {
    std::array<LiveStage,5> stages;
    uint32_t received=0,total=0;
    uint64_t deadlineUs=0,problemUs=0;
    uint32_t problemFrame=0;
    std::string problem="none";
};
// Presentation-only, bounded snapshot. Never read by planner/controller or serialized as feedback.
class LivePipeline {
    std::mutex mutex_;
    LivePipelineView view_;
    static void Stamp(LiveStage& s,uint32_t frame,uint32_t stream,uint64_t at,const std::string& reason){
        // Callback observation order can differ from source time across producer threads.
        if(at<s.eventUs)return;
        s.frame=frame;s.stream=stream;s.eventUs=at;s.reason=reason.substr(0,96);
    }
    void Problem(uint32_t frame,uint64_t at,const std::string& why){
        if(at<view_.problemUs)return;
        view_.problemFrame=frame;view_.problemUs=at;view_.problem=why.substr(0,96);
    }
public:
    void Arrival(const net::FrameAckInfo& a,uint64_t now){
        std::lock_guard lock(mutex_);auto& s=view_.stages[0];++s.count;
        if(!a.valid){return;} // Packet receipt does not prove fragment adoption.
        if(now<s.eventUs)return;
        const bool same=s.frame==a.frameId&&s.stream==a.streamId;
        const auto reason=a.missingChunkCount?(same&&(s.reason=="delta_passive"||s.reason=="idr_passive")?s.reason:"receiving"):"chunks_complete";
        Stamp(s,a.frameId,a.streamId,now,reason);
        view_.received=a.receivedChunkCount;view_.total=a.chunkCount;view_.deadlineUs=a.recoveryDeadlineUs;
    }
    void Recovery(const net::FrameAckInfo& a,const char* event,const char* outcome,uint64_t now){
        const std::string kind=event,result=outcome;
        std::lock_guard lock(mutex_);auto& s=view_.stages[0];std::string reason;
        if(kind=="delta-passive-enter")reason="delta_passive";
        else if(kind=="idr-passive-wait")reason="idr_passive";
        else if(kind=="missing-request-held-capture-unknown"||kind=="missing-ack-held-capture-unknown")reason="capture_unknown";
        else if(result=="expired"||result=="rejected"){
            reason=result=="expired"?"recovery_expired":"assembly_rejected";
            ++s.rejected;Problem(a.frameId,now,reason);
        }else return;
        if(now>=s.eventUs){Stamp(s,a.frameId,a.streamId,now,reason);view_.received=a.receivedChunkCount;view_.total=a.chunkCount;view_.deadlineUs=a.recoveryDeadlineUs;}
    }
    void Event(const net::DecodeTraceEvent& e){
        std::lock_guard lock(mutex_);const std::string kind=e.event;int stage=-1;bool good=false,bad=false;
        if(kind=="reassembled"){stage=1;good=true;}
        else if(kind=="decode_dequeued"||kind=="au_validated"){stage=1;}
        else if(kind=="completed_rejected"){stage=1;bad=true;}
        else if(kind=="decoded_output"){stage=2;good=true;}
        else if(kind=="input_accepted"||kind=="reference_uncertain"||kind=="recovery_pending"){stage=2;}
        else if(kind=="input_rejected"||kind=="input_abandoned"||kind=="decoder_failed"){stage=2;bad=true;}
        else if(kind=="recognition_accepted"){stage=3;good=true;}
        else if(kind=="recognition_rejected"){stage=3;bad=true;}
        else if(kind=="control_used"){stage=4;good=true;}
        else if(kind=="control_rejected"){stage=4;bad=true;}
        if(stage<0)return;
        auto& s=view_.stages[stage];if(good)++s.count;if(bad)++s.rejected;
        const std::string why=kind=="input_accepted"?"decoder_output_wait":
            kind=="decoded_output"?"decoded":kind=="reassembled"?"assembled":kind=="au_validated"?"validated":
            kind=="decode_dequeued"?"dequeued":kind=="recognition_accepted"?"recognized":e.reason;
        Stamp(s,e.frameId,e.streamId,e.timeUs,why);
        if(bad||kind=="reference_uncertain")Problem(e.frameId,e.timeUs,why);
    }
    LivePipelineView Snapshot(){std::lock_guard lock(mutex_);return view_;}
};
inline std::wstring LiveReason(const std::string& r){
    if(r=="not_started")return L"まだ観測なし";
    if(r=="receiving")return L"断片を受信中";
    if(r=="chunks_complete"||r=="assembled")return L"全断片が揃いました";
    if(r=="delta_passive")return L"通常画像の到着待ち";
    if(r=="idr_passive")return L"IDRの到着待ち";
    if(r=="capture_unknown")return L"撮影時刻待ち・要求保留";
    if(r=="recovery_expired")return L"回復期限切れ・破棄";
    if(r=="assembly_rejected")return L"再構成を拒否";
    if(r=="awaiting_initial_idr")return L"最初のIDRを待っています";
    if(r=="awaiting_idr")return L"参照回復用IDR待ち";
    if(r=="frame_gap")return L"画像欠落・参照が途切れた";
    if(r=="decoder_output_wait")return L"入力済み・画素出力待ち";
    if(r=="decoded")return L"実画像を復号しました";
    if(r=="validated")return L"CRC・NAL検査を通過";
    if(r=="dequeued")return L"復号処理へ取り出し";
    if(r=="recognized")return L"位置を推定しました";
    if(r=="no_image")return L"使える観測がありません";
    if(r=="observation_expired"||r=="image_expired")return L"画像が古いため停止";
    if(r=="uncertainty_stop")return L"位置の不確かさで停止";
    if(r=="wall_margin_stop")return L"壁との余裕を確保";
    if(r=="image_feedback")return L"画像に基づき指令生成";
    if(r=="marker_missing")return L"目印を検出できません";
    if(r=="pose_reacquiring")return L"位置を再取得しています";
    if(r=="pose_rejected"||r=="landmark_inconsistent"||r=="ambiguous_markers")return L"目印の整合性を確認中";
    if(r=="pose_jump"||r=="pose_history_inconsistent")return L"位置の急変を検出";
    if(r=="stale_at_receive")return L"認識時点で画像が古い";
    if(r=="identity_unmatched")return L"画像ID・参照が不確か";
    if(r=="invalid_observation")return L"有効な位置観測待ち";
    if(r=="out_of_order"||r=="late_or_duplicate_no_replay")return L"古い画像・順序逆転";
    if(r=="decoder_init_failed")return L"デコーダ初期化失敗";
    if(r=="watchdog_timeout")return L"通信断監視・停止";
    if(r=="command_expired")return L"指令期限切れ・停止";
    if(r=="awaiting_command")return L"指令の到着待ち";
    if(r=="active")return L"受信指令を適用";
    if(r=="invalid_metadata"||r=="invalid_pixels"||r=="nonfinite_pose")return L"画像・位置情報が不正";
    if(r=="none")return L"記録なし";
    // Unknown reasons remain explicit instead of being translated to success.
    return L"詳細コードを確認";
}
}

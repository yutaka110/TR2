#include "DiagnosticJournal.h"
#include "NetworkVideoReceiver.h"

#include "PacketProtocol.h"
#include "FrameIdentityLedger.h"
#include "UdpReceiver.h"
#include "../externals/DirectXTex/DirectXTex.h"

#include <Windows.h>
#include <mfapi.h>
#include <mferror.h>
#include <mfidl.h>
#include <mfobjects.h>
#include <mftransform.h>
#include <codecapi.h>
#include <wmcodecdsp.h>
#include <wrl.h>

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <memory>
#include <sstream>
#include <thread>
#include <vector>

namespace net {
namespace {

using Microsoft::WRL::ComPtr;

constexpr double kDefaultFreshnessDropThresholdMs = 120.0;
constexpr double kLatencyFreshnessPressureMs = 80.0;
constexpr double kLatencyFreshnessMaxExtraMs = 25.0;
constexpr double kLatencyFreshnessJitterExtraMs = 5.0;
constexpr size_t kDecodedFrameQueueCapacity = 3;
constexpr size_t kPredecodeCoalesceQueueThreshold = 2;
constexpr uint32_t kCompletedFrameWaitTimeoutMs = 4;
constexpr double kArrivalGapRatioThreshold = 0.70;
constexpr double kJitterSpikeThresholdMs = 20.0;

const char* ClassifySteadyPopGap(
    double popGapMs,
    double completedQueuePushIntervalMs,
    double completedQueuePopAgeMs,
    uint32_t completedQueueSize,
    uint32_t decodedQueueSize,
    double receiverJitterMs
) {
    const double arrivalRatio =
        popGapMs > 0.0 ? completedQueuePushIntervalMs / popGapMs : 0.0;

    if (completedQueueSize == 0 &&
        decodedQueueSize == 0 &&
        arrivalRatio >= kArrivalGapRatioThreshold) {
        return receiverJitterMs >= kJitterSpikeThresholdMs
            ? "arrival-gap-jitter-spike"
            : "arrival-gap";
    }

    if (completedQueueSize > 0 ||
        (popGapMs > 0.0 &&
            completedQueuePopAgeMs / popGapMs >= kArrivalGapRatioThreshold)) {
        return "completed-queue-wait";
    }

    if (decodedQueueSize > 0) {
        return "decoded-queue-backpressure";
    }

    return "scheduler-gap";
}

void SetCodecApiU32(IMFTransform* transform, const GUID& key, ULONG value) {
    if (!transform) {
        return;
    }

    ComPtr<ICodecAPI> codecApi;
    if (FAILED(transform->QueryInterface(IID_PPV_ARGS(&codecApi))) || !codecApi) {
        return;
    }

    VARIANT variant{};
    VariantInit(&variant);
    variant.vt = VT_UI4;
    variant.ulVal = value;
    codecApi->SetValue(&key, &variant);
    VariantClear(&variant);
}

enum class H264DecodeStatus {
    Decoded,
    NeedMoreInput,
    Failed
};

struct H264AccessUnitValidation {
    bool valid = false;
    bool decoderSync = false;
    bool hasIdr = false;
    bool hasSps = false;
    bool hasPps = false;
    uint16_t nalCount = 0;
    std::string reason;
};

const char* ToString(H264DecodeStatus status) {
    switch (status) {
    case H264DecodeStatus::Decoded:
        return "Decoded";
    case H264DecodeStatus::NeedMoreInput:
        return "NeedMoreInput";
    case H264DecodeStatus::Failed:
        return "Failed";
    default:
        return "Unknown";
    }
}

void TraceH264Receive(
    uint32_t frameId,
    uint32_t headerFrameId,
    uint8_t flags,
    bool decoderSync,
    bool decoderWasSynced,
    bool decoderHasSync,
    const char* decodeStatus,
    uint32_t width,
    uint32_t height,
    size_t payloadBytes,
    const char* reason,
    uint64_t inputPtsUs = 0,
    bool outputPtsValid = false,
    int64_t outputPts100ns = 0,
    uint32_t resolvedFrameId = 0,
    uint64_t resolvedCaptureUs = 0,
    uint64_t resolvedPtsUs = 0,
    bool identityMatched = false) {
    const bool shouldLog =
        frameId <= 180 ||
        decoderSync ||
        !decoderHasSync ||
        (decodeStatus && std::strcmp(decodeStatus, "Decoded") != 0) ||
        (frameId % 60u) == 0u;
    if (!shouldLog) {
        return;
    }

    {
        std::ostringstream debug;
        debug
            << "[H264RX] frameId=" << frameId
            << " headerFrameId=" << headerFrameId
            << " flags=0x" << std::hex << static_cast<unsigned>(flags) << std::dec
            << " decoderSync=" << (decoderSync ? "true" : "false")
            << " decoderWasSynced=" << (decoderWasSynced ? "true" : "false")
            << " decoderHasSync=" << (decoderHasSync ? "true" : "false")
            << " decodeStatus=" << (decodeStatus ? decodeStatus : "")
            << " size=" << width << "x" << height
            << " payloadBytes=" << payloadBytes
            << " reason=" << (reason ? reason : "")
            << "\n";
        if(!net::DiagnosticsDeferred())OutputDebugStringA(debug.str().c_str());
    }

    static std::mutex traceMutex;
    static net::DiagnosticFile traceFile;
    static bool traceFileInitAttempted = false;

    std::lock_guard<std::mutex> lock(traceMutex);
    if (!traceFileInitAttempted) {
        traceFileInitAttempted = true;
        if(!net::DiagnosticsDeferred())CreateDirectoryA("logs", nullptr);

        SYSTEMTIME localTime{};
        GetLocalTime(&localTime);
        char path[MAX_PATH]{};
        sprintf_s(
            path,
            "logs\\h264_receive_trace_%04u%02u%02u_%02u%02u%02u.csv",
            static_cast<unsigned>(localTime.wYear),
            static_cast<unsigned>(localTime.wMonth),
            static_cast<unsigned>(localTime.wDay),
            static_cast<unsigned>(localTime.wHour),
            static_cast<unsigned>(localTime.wMinute),
            static_cast<unsigned>(localTime.wSecond));

        traceFile.open(path, std::ios::out | std::ios::trunc);
        if (traceFile.is_open()) {
            traceFile
                << "frameId,headerFrameId,flags,decoderSync,"
                << "decoderWasSynced,decoderHasSync,decodeStatus,"
                << "width,height,payloadBytes,reason,inputPtsUs,outputPtsValid,outputPts100ns,resolvedFrameId,resolvedCaptureUs,resolvedPtsUs,identityMatched\n";
        }
    }

    if (!traceFile.is_open()) {
        return;
    }

    traceFile
        << frameId << ','
        << headerFrameId << ','
        << static_cast<unsigned>(flags) << ','
        << (decoderSync ? 1 : 0) << ','
        << (decoderWasSynced ? 1 : 0) << ','
        << (decoderHasSync ? 1 : 0) << ','
        << '"' << (decodeStatus ? decodeStatus : "") << '"' << ','
        << width << ','
        << height << ','
        << payloadBytes << ','
        << '"' << (reason ? reason : "") << '"' << ','
        << inputPtsUs << ',' << (outputPtsValid ? 1 : 0) << ',' << outputPts100ns
        << ',' << resolvedFrameId << ',' << resolvedCaptureUs << ',' << resolvedPtsUs << ',' << (identityMatched ? 1 : 0)
        << '\n';
    traceFile.flush();
}

bool FindH264StartCode(
    const uint8_t* data,
    size_t size,
    size_t from,
    size_t& outOffset,
    size_t& outLength) {
    if (!data || from >= size) {
        return false;
    }

    for (size_t i = from; i + 2 < size; ++i) {
        if (data[i] == 0 && data[i + 1] == 0 && data[i + 2] == 1) {
            outOffset = i;
            outLength = 3;
            return true;
        }
        if (i + 3 < size &&
            data[i] == 0 &&
            data[i + 1] == 0 &&
            data[i + 2] == 0 &&
            data[i + 3] == 1) {
            outOffset = i;
            outLength = 4;
            return true;
        }
    }

    return false;
}

H264AccessUnitValidation ValidateH264AccessUnit(
    const CompletedFrame& frame,
    const H264AccessUnitPayloadHeader& auHeader) {
    H264AccessUnitValidation result{};

    if (auHeader.headerBytes != kH264AccessUnitPayloadHeaderSize &&
        auHeader.headerBytes != kH264AccessUnitPayloadHeaderV2Size &&
        auHeader.headerBytes != kH264AccessUnitPayloadHeaderV3Size) {
        result.reason = "invalid-header-size";
        return result;
    }

    const size_t expectedPayloadBytes =
        static_cast<size_t>(auHeader.headerBytes) +
        static_cast<size_t>(auHeader.accessUnitBytes);
    if (frame.data.size() != expectedPayloadBytes) {
        result.reason = "payload-size-mismatch";
        return result;
    }

    if (auHeader.frameId != frame.frameId) {
        result.reason = "frame-id-mismatch";
        return result;
    }

    const uint8_t* accessUnit =
        frame.data.data() + auHeader.headerBytes;
    const size_t accessUnitBytes = auHeader.accessUnitBytes;

    if (auHeader.magic == kH264AccessUnitPayloadMagicV2 ||
        auHeader.magic == kH264AccessUnitPayloadMagicV3) {
        const uint32_t calculatedCrc =
            ComputeCrc32(accessUnit, accessUnitBytes);
        if (calculatedCrc != auHeader.accessUnitCrc32) {
            result.reason = "crc-mismatch";
            return result;
        }
    }

    size_t offset = 0;
    size_t startCodeOffset = 0;
    size_t startCodeLength = 0;
    bool hasVcl = false;

    while (FindH264StartCode(
        accessUnit,
        accessUnitBytes,
        offset,
        startCodeOffset,
        startCodeLength)) {
        const size_t nalHeaderOffset = startCodeOffset + startCodeLength;
        if (nalHeaderOffset >= accessUnitBytes) {
            result.reason = "empty-nal";
            return result;
        }

        size_t nextStartCodeOffset = 0;
        size_t nextStartCodeLength = 0;
        const bool hasNextStartCode = FindH264StartCode(
            accessUnit,
            accessUnitBytes,
            nalHeaderOffset + 1,
            nextStartCodeOffset,
            nextStartCodeLength);
        const size_t nalEnd =
            hasNextStartCode ? nextStartCodeOffset : accessUnitBytes;
        if (nalEnd <= nalHeaderOffset) {
            result.reason = "zero-sized-nal";
            return result;
        }

        const uint8_t nalHeader = accessUnit[nalHeaderOffset];
        if ((nalHeader & 0x80u) != 0) {
            result.reason = "forbidden-zero-bit";
            return result;
        }

        const uint8_t nalType = nalHeader & 0x1Fu;
        result.nalCount++;
        result.hasIdr = result.hasIdr || nalType == 5;
        result.hasSps = result.hasSps || nalType == 7;
        result.hasPps = result.hasPps || nalType == 8;
        hasVcl = hasVcl || nalType == 1 || nalType == 5;

        offset = nalEnd;
        (void)nextStartCodeLength;
    }

    if (result.nalCount == 0) {
        result.reason = "no-annexb-nals";
        return result;
    }
    if (auHeader.nalUnitCount != 0 &&
        auHeader.nalUnitCount != result.nalCount) {
        result.reason = "nal-count-mismatch";
        return result;
    }
    if (!hasVcl) {
        result.reason = "no-vcl-nal";
        return result;
    }

    const bool headerIdr =
        (auHeader.flags & H264AccessUnitFlag_Idr) != 0;
    const bool headerSpsPps =
        (auHeader.flags & H264AccessUnitFlag_ContainsSpsPps) != 0;
    const bool headerSync =
        (auHeader.flags & H264AccessUnitFlag_DecoderSync) != 0;

    if (headerIdr != result.hasIdr) {
        result.reason = "idr-flag-mismatch";
        return result;
    }
    if (headerSpsPps != (result.hasSps || result.hasPps)) {
        result.reason = "sps-pps-flag-mismatch";
        return result;
    }
    if (headerSync && !result.hasIdr) {
        result.reason = "sync-without-idr";
        return result;
    }
    if (result.hasIdr && (!result.hasSps || !result.hasPps)) {
        result.reason = "idr-without-sps-pps";
        return result;
    }

    result.decoderSync = result.hasIdr && result.hasSps && result.hasPps;
    result.valid = true;
    result.reason = "ok";
    return result;
}

class H264CpuDecoder {
public:
    DecodeTraceObserver observer;
    static uint64_t Clock(){return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count());}
    void Event(const char* event,uint32_t frame=0,uint64_t capture=0,bool idr=false,const char* reason="",uint64_t input=0,uint64_t generation=0,bool trusted=false){
        if(observer)observer({event,frame,streamId_,Clock(),capture,generation?generation:generation_,input,idr,trusted,reason});
    }
    ~H264CpuDecoder() {
        Shutdown();
    }

    bool Initialize(uint32_t width, uint32_t height) {
        Shutdown();

        if (width == 0 || height == 0) {
            return false;
        }

        width_ = width;
        height_ = height;

        HRESULT hr = CoCreateInstance(
            CLSID_CMSH264DecoderMFT,
            nullptr,
            CLSCTX_INPROC_SERVER,
            IID_PPV_ARGS(&decoder_));
        if (FAILED(hr)) {
            OutputDebugStringA("[NetworkVideoReceiver] H.264 decoder create failed.\n");
            return false;
        }

        ComPtr<IMFAttributes> decoderAttributes;
        if (SUCCEEDED(decoder_->GetAttributes(&decoderAttributes)) &&
            decoderAttributes) {
            decoderAttributes->SetUINT32(MF_LOW_LATENCY, TRUE);
        }
        SetCodecApiU32(decoder_.Get(), CODECAPI_AVLowLatencyMode, 1);

        ComPtr<IMFMediaType> inputType;
        hr = MFCreateMediaType(&inputType);
        if (FAILED(hr)) {
            return false;
        }
        inputType->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
        inputType->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264);
        MFSetAttributeSize(inputType.Get(), MF_MT_FRAME_SIZE, width_, height_);
        MFSetAttributeRatio(inputType.Get(), MF_MT_FRAME_RATE, 30, 1);
        inputType->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);

        hr = decoder_->SetInputType(0, inputType.Get(), 0);
        if (FAILED(hr)) {
            OutputDebugStringA("[NetworkVideoReceiver] H.264 decoder input type failed.\n");
            Shutdown();
            return false;
        }

        if (!SetOutputType()) {
            Shutdown();
            return false;
        }

        decoder_->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
        decoder_->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0);
        synced_ = false;
        discontinuity_ = true;
        return true;
    }

    void Shutdown() {
        identities_.Clear();
        pendingOutputs_.clear();
        streamId_ = 0;
        lastInputFrameId_ = 0;
        if (decoder_) {
            decoder_->ProcessMessage(MFT_MESSAGE_COMMAND_FLUSH, 0);
            decoder_->ProcessMessage(MFT_MESSAGE_NOTIFY_END_OF_STREAM, 0);
            decoder_.Reset();
        }
        width_ = 0;
        height_ = 0;
        outputSubtype_ = GUID_NULL;
        outputStride_ = 0;
        outputSampleBytes_ = 0;
        synced_ = false;
        discontinuity_ = true;
    }

    bool IsInitializedFor(uint32_t width, uint32_t height) const {
        return decoder_ && width_ == width && height_ == height;
    }

    bool HasSync() const {
        return synced_;
    }

    void MarkReferenceBroken(const char* reason="decoder_error") {
        const bool ending=std::string(reason)=="end_of_stream";
        if(!ending)Event("reference_uncertain",lastInputFrameId_,0,false,reason);
        for(const auto& entry:identities_.Entries()){
            const auto& i=entry.second;Event("input_abandoned",i.frameId,i.captureUs,i.idr,reason,i.decoderInputUs,i.referenceGeneration);
        }
        Event(ending?"decoder_drained":"recovery_pending",lastInputFrameId_,0,false,reason);
        identities_.Clear();
        pendingOutputs_.clear();
        synced_ = false;
        discontinuity_ = true;
        if (decoder_) {
            decoder_->ProcessMessage(MFT_MESSAGE_COMMAND_FLUSH, 0);
        }
    }

    H264DecodeStatus Decode(
        const uint8_t* data,
        size_t size,
        uint64_t ptsUs,
        bool decoderSync,
        DecodedVideoFrame& outFrame,
        bool requireContiguous = false) {
        if (streamId_ != 0 && streamId_ != outFrame.streamId) { MarkReferenceBroken("stream_change"); lastInputFrameId_=0; }
        // A late/duplicate AU cannot repair already flushed decoder history.
        if(requireContiguous&&lastInputFrameId_!=0&&outFrame.frameId<=lastInputFrameId_){
            Event("input_rejected",outFrame.frameId,outFrame.cameraCaptureCompletedTimeUs,decoderSync,"late_or_duplicate_no_replay");
            return H264DecodeStatus::NeedMoreInput;
        }
        if(requireContiguous&&lastInputFrameId_!=0&&outFrame.frameId!=lastInputFrameId_+1) MarkReferenceBroken("frame_gap");
        lastInputFrameId_=outFrame.frameId;
        streamId_ = outFrame.streamId;
        outFrame.h264IdentityMatched = false;
        outFrame.rgba.clear();
        outFrame.nv12Y.clear();
        outFrame.nv12UV.clear();
        outFrame.nv12YPitch = 0;
        outFrame.nv12UVPitch = 0;
        if (!decoder_ || !data || size == 0 || ptsUs > static_cast<uint64_t>(INT64_MAX / 10)) {
            return H264DecodeStatus::Failed;
        }

        if (!synced_ && !decoderSync) {
            Event("input_rejected",outFrame.frameId,outFrame.cameraCaptureCompletedTimeUs,false,"awaiting_idr");
            return H264DecodeStatus::NeedMoreInput;
        }
        const bool wasSyncedBeforeInput = synced_;

        ComPtr<IMFSample> sample;
        HRESULT hr = MFCreateSample(&sample);
        if (FAILED(hr)) {
            return H264DecodeStatus::Failed;
        }

        ComPtr<IMFMediaBuffer> buffer;
        hr = MFCreateMemoryBuffer(static_cast<DWORD>(size), &buffer);
        if (FAILED(hr)) {
            return H264DecodeStatus::Failed;
        }

        BYTE* dst = nullptr;
        DWORD maxLen = 0;
        hr = buffer->Lock(&dst, &maxLen, nullptr);
        if (FAILED(hr)) {
            return H264DecodeStatus::Failed;
        }
        std::memcpy(dst, data, size);
        buffer->Unlock();
        buffer->SetCurrentLength(static_cast<DWORD>(size));

        sample->AddBuffer(buffer.Get());
        sample->SetSampleTime(static_cast<LONGLONG>(ptsUs * 10));
        sample->SetSampleDuration(333333);

        if (decoderSync || discontinuity_) {
            ComPtr<IMFAttributes> attrs;
            if (SUCCEEDED(sample.As(&attrs)) && attrs) {
                attrs->SetUINT32(MFSampleExtension_CleanPoint, decoderSync ? TRUE : FALSE);
                if (discontinuity_) {
                    attrs->SetUINT32(MFSampleExtension_Discontinuity, TRUE);
                }
            }
        }

        hr = decoder_->ProcessInput(0, sample.Get(), 0);
        if (hr == MF_E_NOTACCEPTING) {
            DecodedVideoFrame discarded;
            if (DrainOne(discarded) == H264DecodeStatus::Decoded) pendingOutputs_.push_back(std::move(discarded));
            hr = decoder_->ProcessInput(0, sample.Get(), 0);
        }
        if (FAILED(hr)) {
            MarkReferenceBroken();
            return H264DecodeStatus::Failed;
        }

        FrameIdentity identity{outFrame.frameId,outFrame.streamId,outFrame.width,outFrame.height,
            ptsUs,outFrame.cameraCaptureCompletedTimeUs,outFrame.encoderOutputTimeUs,
            outFrame.sendTimeUs,outFrame.receiveTimeUs};
        if(decoderSync)++generation_;
        identity.referenceGeneration=generation_;identity.decoderInputUs=Clock();identity.idr=decoderSync;
        if (ptsUs > static_cast<uint64_t>(INT64_MAX / 10) || !identities_.Insert(static_cast<int64_t>(ptsUs * 10),identity)) {
            MarkReferenceBroken();
            return H264DecodeStatus::Failed;
        }
        discontinuity_ = false;
        Event("input_accepted",identity.frameId,identity.captureUs,decoderSync,"process_input_ok",identity.decoderInputUs,identity.referenceGeneration);
        if (decoderSync) {
            synced_ = true;
        }

        H264DecodeStatus status = DrainOne(outFrame);
        if (!pendingOutputs_.empty()) {
            if (status == H264DecodeStatus::Decoded) pendingOutputs_.push_back(std::move(outFrame));
            outFrame=std::move(pendingOutputs_.front()); pendingOutputs_.pop_front();
            status=H264DecodeStatus::Decoded;
        }
        if (status == H264DecodeStatus::Failed) {
            MarkReferenceBroken();
            if (decoderSync && !wasSyncedBeforeInput) {
                return H264DecodeStatus::NeedMoreInput;
            }
        }
        return status;
    }

    std::vector<DecodedVideoFrame> Drain() {
        std::vector<DecodedVideoFrame> result;
        while (!pendingOutputs_.empty()) { result.push_back(std::move(pendingOutputs_.front())); pendingOutputs_.pop_front(); }
        if (!decoder_) return result;
        decoder_->ProcessMessage(MFT_MESSAGE_NOTIFY_END_OF_STREAM,0);
        decoder_->ProcessMessage(MFT_MESSAGE_COMMAND_DRAIN,0);
        for (unsigned i=0;i<256;++i) {
            DecodedVideoFrame output;
            if (DrainOne(output)!=H264DecodeStatus::Decoded) break;
            result.push_back(std::move(output));
        }
        MarkReferenceBroken("end_of_stream");
        return result;
    }

private:
    static const char* FormatName(const GUID& subtype) {
        if (subtype == MFVideoFormat_NV12) {
            return "NV12";
        }
        if (subtype == MFVideoFormat_RGB32) {
            return "RGB32";
        }
        return "unknown";
    }

    bool TrySetOutputSubtype(const GUID& subtype, IMFMediaType* available = nullptr) {
        ComPtr<IMFMediaType> outputType;
        HRESULT hr = S_OK;
        if(available) outputType=available;
        else hr = MFCreateMediaType(&outputType);
        if (FAILED(hr)) {
            return false;
        }

        if(!available) {
        outputType->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
        outputType->SetGUID(MF_MT_SUBTYPE, subtype);
        MFSetAttributeSize(outputType.Get(), MF_MT_FRAME_SIZE, width_, height_);
        MFSetAttributeRatio(outputType.Get(), MF_MT_FRAME_RATE, 30, 1);
        outputType->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_Progressive);
        }

        hr = decoder_->SetOutputType(0, outputType.Get(), 0);
        if (FAILED(hr)) {
            return false;
        }

        ComPtr<IMFMediaType> currentType;
        if (SUCCEEDED(decoder_->GetOutputCurrentType(0, &currentType)) &&
            currentType) {
            UINT32 storageWidth=width_,storageHeight=height_;
            if(SUCCEEDED(MFGetAttributeSize(currentType.Get(),MF_MT_FRAME_SIZE,&storageWidth,&storageHeight))) {
                if(storageWidth<width_||storageHeight<height_)return false;
                outputStorageHeight_=storageHeight;
            } else outputStorageHeight_=height_;
            GUID currentSubtype{};
            if (SUCCEEDED(currentType->GetGUID(MF_MT_SUBTYPE, &currentSubtype))) {
                outputSubtype_ = currentSubtype;
            }
            else {
                outputSubtype_ = subtype;
            }

            UINT32 strideAttribute = 0;
            if (SUCCEEDED(currentType->GetUINT32(
                    MF_MT_DEFAULT_STRIDE,
                    &strideAttribute))) {
                outputStride_ = static_cast<LONG>(strideAttribute);
            }
            else {
                outputStride_ = 0;
            }

            UINT32 sampleSize = 0;
            if (SUCCEEDED(currentType->GetUINT32(MF_MT_SAMPLE_SIZE, &sampleSize))) {
                outputSampleBytes_ = sampleSize;
            }
            else {
                outputSampleBytes_ = 0;
            }
        }
        else {
            outputStorageHeight_=height_;
            outputSubtype_ = subtype;
            outputStride_ = 0;
            outputSampleBytes_ = 0;
        }

        if (outputStride_ == 0) {
            LONG defaultStride = 0;
            if (SUCCEEDED(MFGetStrideForBitmapInfoHeader(
                    outputSubtype_.Data1,
                    width_,
                    &defaultStride))) {
                outputStride_ = defaultStride;
            }
        }

        if (outputSubtype_ == MFVideoFormat_RGB32) {
            if (outputStride_ == 0) {
                outputStride_ = static_cast<LONG>(width_) * 4;
            }
            const size_t strideBytes =
                static_cast<size_t>(std::abs(outputStride_));
            outputSampleBytes_ =
                (std::max)(
                    outputSampleBytes_,
                    strideBytes * static_cast<size_t>(height_));
        }
        else if (outputSubtype_ == MFVideoFormat_NV12) {
            if (outputStride_ == 0) {
                outputStride_ = static_cast<LONG>(width_);
            }
            const size_t strideBytes =
                static_cast<size_t>(std::abs(outputStride_));
            outputSampleBytes_ =
                (std::max)(
                    outputSampleBytes_,
                    strideBytes * static_cast<size_t>(outputStorageHeight_) * 3u / 2u);
        }
        else {
            outputStride_ = 0;
            outputSampleBytes_ = 0;
            return false;
        }

        std::ostringstream oss;
        oss
            << "[NetworkVideoReceiver] H.264 decoder output selected: "
            << FormatName(outputSubtype_)
            << " stride=" << outputStride_
            << " bytes=" << outputSampleBytes_
            << "\n";
        OutputDebugStringA(oss.str().c_str());
        return true;
    }

    bool SetOutputType() {
        const GUID kPreferredSubtypes[] = {
            MFVideoFormat_NV12,
            MFVideoFormat_RGB32,
        };

        for (const GUID& preferredSubtype : kPreferredSubtypes) {
            for (DWORD index = 0;; ++index) {
                ComPtr<IMFMediaType> availableType;
                HRESULT hr = decoder_->GetOutputAvailableType(
                    0,
                    index,
                    &availableType);
                if (hr == MF_E_NO_MORE_TYPES) {
                    break;
                }
                if (FAILED(hr) || !availableType) {
                    break;
                }

                GUID subtype{};
                if (FAILED(availableType->GetGUID(MF_MT_SUBTYPE, &subtype))) {
                    continue;
                }
                if (subtype == preferredSubtype &&
                    TrySetOutputSubtype(preferredSubtype,availableType.Get())) {
                    return true;
                }
            }
        }

        if (TrySetOutputSubtype(MFVideoFormat_NV12)) {
            return true;
        }
        if (TrySetOutputSubtype(MFVideoFormat_RGB32)) {
            return true;
        }

        OutputDebugStringA(
            "[NetworkVideoReceiver] H.264 decoder output type negotiation failed.\n");
        return false;
    }

    bool ConvertRgb32ToRgba(
        const uint8_t* src,
        size_t bytes,
        DecodedVideoFrame& outFrame) const {
        const size_t rowBytes = static_cast<size_t>(width_) * 4u;
        const size_t requiredBytes =
            static_cast<size_t>(std::abs(outputStride_)) *
            static_cast<size_t>(height_);
        if (!src || outputStride_ <= 0 || bytes < requiredBytes) {
            return false;
        }

        outFrame.format = DecodedVideoFrameFormat::Rgba8;
        outFrame.rgba.resize(
            static_cast<size_t>(width_) *
            static_cast<size_t>(height_) *
            4u);
        for (uint32_t y = 0; y < height_; ++y) {
            const uint8_t* row =
                src + static_cast<size_t>(y) * static_cast<size_t>(outputStride_);
            uint8_t* dst =
                outFrame.rgba.data() + static_cast<size_t>(y) * rowBytes;
            for (uint32_t x = 0; x < width_; ++x) {
                const size_t i = static_cast<size_t>(x) * 4u;
                dst[i + 0] = row[i + 2];
                dst[i + 1] = row[i + 1];
                dst[i + 2] = row[i + 0];
                dst[i + 3] = row[i + 3];
            }
        }
        return true;
    }

    bool CopyNv12Planes(
        const uint8_t* src,
        size_t bytes,
        DecodedVideoFrame& outFrame) const {
        if (!src || outputStride_ <= 0 || width_ == 0 || height_ == 0) {
            return false;
        }

        const size_t stride = static_cast<size_t>(outputStride_);
        const size_t yPlaneBytes = stride * static_cast<size_t>(outputStorageHeight_);
        const size_t uvPlaneBytes = stride * static_cast<size_t>(height_ / 2u);
        if (bytes < yPlaneBytes + uvPlaneBytes || stride < width_) {
            return false;
        }

        const uint8_t* yPlane = src;
        const uint8_t* uvPlane = src + yPlaneBytes;

        outFrame.format = DecodedVideoFrameFormat::Nv12;
        outFrame.nv12YPitch = width_;
        outFrame.nv12UVPitch = width_;
        outFrame.nv12Y.resize(
            static_cast<size_t>(width_) * static_cast<size_t>(height_));
        outFrame.nv12UV.resize(
            static_cast<size_t>(width_) * static_cast<size_t>(height_ / 2u));

        for (uint32_t y = 0; y < height_; ++y) {
            std::memcpy(
                outFrame.nv12Y.data() + static_cast<size_t>(y) * width_,
                yPlane + static_cast<size_t>(y) * stride,
                width_);
        }
        for (uint32_t y = 0; y < height_ / 2u; ++y) {
            std::memcpy(
                outFrame.nv12UV.data() + static_cast<size_t>(y) * width_,
                uvPlane + static_cast<size_t>(y) * stride,
                width_);
        }
        return true;
    }

    H264DecodeStatus DrainOne(DecodedVideoFrame& outFrame) {
        outFrame.h264IdentityMatched = false;
        outFrame.h264OutputSampleTimeValid = false;
        outFrame.h264OutputSampleTime100ns = 0;
        outFrame.rgba.clear();
        outFrame.nv12Y.clear();
        outFrame.nv12UV.clear();
        outFrame.nv12YPitch = 0;
        outFrame.nv12UVPitch = 0;

        MFT_OUTPUT_STREAM_INFO info{};
        HRESULT hr = decoder_->GetOutputStreamInfo(0, &info);
        if (FAILED(hr)) {
            fprintf(stderr,"[H264Decoder] output info failed hr=0x%08lx\n",static_cast<unsigned long>(hr));
            return H264DecodeStatus::Failed;
        }

        ComPtr<IMFSample> sample;
        ComPtr<IMFMediaBuffer> buffer;
        if ((info.dwFlags & MFT_OUTPUT_STREAM_PROVIDES_SAMPLES) == 0) {
            hr = MFCreateSample(&sample);
            if (FAILED(hr)) {
                return H264DecodeStatus::Failed;
            }
            const DWORD bufferBytes =
                (std::max<DWORD>)(
                    info.cbSize,
                    static_cast<DWORD>(outputSampleBytes_));
            hr = MFCreateMemoryBuffer(bufferBytes, &buffer);
            if (FAILED(hr)) {
                return H264DecodeStatus::Failed;
            }
            sample->AddBuffer(buffer.Get());
        }

        MFT_OUTPUT_DATA_BUFFER output{};
        output.pSample = sample.Get();
        DWORD status = 0;
        hr = decoder_->ProcessOutput(0, 1, &output, &status);
        ComPtr<IMFCollection> outputEvents;
        if(output.pEvents){outputEvents.Attach(output.pEvents);output.pEvents=nullptr;}
        if (hr == MF_E_TRANSFORM_NEED_MORE_INPUT) {
            if (output.pSample && output.pSample != sample.Get()) {
                output.pSample->Release();
            }
            return H264DecodeStatus::NeedMoreInput;
        }
        if (hr == MF_E_TRANSFORM_STREAM_CHANGE) {
            if (output.pSample && output.pSample != sample.Get()) {
                output.pSample->Release();
            }
            const bool typeReady=SetOutputType();
            if(!typeReady)fprintf(stderr,"[H264Decoder] output type renegotiation failed\n");
            return typeReady?H264DecodeStatus::NeedMoreInput:H264DecodeStatus::Failed;
        }
        if (FAILED(hr) || !output.pSample) {
            fprintf(stderr,"[H264Decoder] ProcessOutput failed hr=0x%08lx status=0x%lx\n",static_cast<unsigned long>(hr),output.dwStatus);
            if (output.pSample && output.pSample != sample.Get()) {
                output.pSample->Release();
            }
            return H264DecodeStatus::Failed;
        }

        DWORD outputLength=0;
        if((output.dwStatus&MFT_OUTPUT_DATA_BUFFER_NO_SAMPLE)==MFT_OUTPUT_DATA_BUFFER_NO_SAMPLE ||
           (SUCCEEDED(output.pSample->GetTotalLength(&outputLength))&&outputLength==0)) {
            // A successful transform call can carry a format event without an image.
            if(output.pSample!=sample.Get())output.pSample->Release();
            return H264DecodeStatus::NeedMoreInput;
        }
        LONGLONG outputSampleTime = 0;
        if (SUCCEEDED(output.pSample->GetSampleTime(&outputSampleTime))) {
            outFrame.h264OutputSampleTime100ns = outputSampleTime;
            outFrame.h264OutputSampleTimeValid = true;
        }

        const auto identity = outFrame.h264OutputSampleTimeValid ? identities_.Take(outputSampleTime) : std::nullopt;
        if (!identity) {
            fprintf(stderr,"[H264Decoder] unmatched output PTS valid=%d pts=%lld bytes=%lu\n",outFrame.h264OutputSampleTimeValid,outputSampleTime,outputLength);
            if (output.pSample != sample.Get()) output.pSample->Release();
            return H264DecodeStatus::Failed;
        }
        outFrame.frameId=identity->frameId; outFrame.streamId=identity->streamId;
        outFrame.width=identity->width; outFrame.height=identity->height;
        outFrame.sendTimeUs=identity->sendUs; outFrame.receiveTimeUs=identity->receiveUs;
        outFrame.cameraCaptureCompletedTimeUs=identity->captureUs;
        outFrame.encoderOutputTimeUs=identity->encoderOutputUs;
        outFrame.h264MatchedSourcePtsUs=identity->ptsUs;
        outFrame.h264IdentityMatched=true;
        outFrame.referenceGeneration=identity->referenceGeneration;
        outFrame.decoderInputUs=identity->decoderInputUs;
        UINT32 corrupted=0;output.pSample->GetUINT32(MFSampleExtension_FrameCorruption,&corrupted);
        outFrame.referenceTrusted=synced_&&corrupted==0;
        ComPtr<IMFMediaBuffer> contiguous;
        hr = output.pSample->ConvertToContiguousBuffer(&contiguous);
        if (FAILED(hr)) {
            if (output.pSample != sample.Get()) {
                output.pSample->Release();
            }
            return H264DecodeStatus::Failed;
        }

        BYTE* src = nullptr;
        DWORD currentLength = 0;
        hr = contiguous->Lock(&src, nullptr, &currentLength);
        if (FAILED(hr)) {
            if (output.pSample != sample.Get()) {
                output.pSample->Release();
            }
            return H264DecodeStatus::Failed;
        }

        if (currentLength < outputSampleBytes_) {
            fprintf(stderr,"[H264Decoder] short output bytes=%lu expected=%zu\n",currentLength,outputSampleBytes_);
            contiguous->Unlock();
            if (output.pSample != sample.Get()) {
                output.pSample->Release();
            }
            return H264DecodeStatus::Failed;
        }

        bool converted = false;
        if (outputSubtype_ == MFVideoFormat_NV12) {
            converted = CopyNv12Planes(src, currentLength, outFrame);
        }
        else if (outputSubtype_ == MFVideoFormat_RGB32) {
            converted = ConvertRgb32ToRgba(src, currentLength, outFrame);
        }

        contiguous->Unlock();
        if (output.pSample != sample.Get()) {
            output.pSample->Release();
        }
        if(converted)Event("decoded_output",outFrame.frameId,outFrame.cameraCaptureCompletedTimeUs,identity->idr,
            outFrame.referenceTrusted?"pixels_and_pts_verified":"corruption_reported",outFrame.decoderInputUs,outFrame.referenceGeneration,outFrame.referenceTrusted);
        if(converted&&!outFrame.referenceTrusted)MarkReferenceBroken("reported_corruption");
        return converted
            ? H264DecodeStatus::Decoded
            : H264DecodeStatus::Failed;
    }

private:
    FrameIdentityLedger identities_;
    uint64_t generation_=0;
    uint32_t streamId_=0;
    uint32_t lastInputFrameId_=0;
    std::deque<DecodedVideoFrame> pendingOutputs_;
    ComPtr<IMFTransform> decoder_;
    uint32_t width_ = 0;
    uint32_t height_ = 0;
    uint32_t outputStorageHeight_ = 0;
    GUID outputSubtype_ = GUID_NULL;
    LONG outputStride_ = 0;
    size_t outputSampleBytes_ = 0;
    bool synced_ = false;
    bool discontinuity_ = true;
};

double FreshnessDropThresholdMs() {
    static const double thresholdMs = []() {
        char buffer[64]{};
        const DWORD length = GetEnvironmentVariableA(
            "RNVP_FRESHNESS_DROP_THRESHOLD_MS",
            buffer,
            static_cast<DWORD>(sizeof(buffer)));
        if (length == 0 || length >= sizeof(buffer)) {
            return kDefaultFreshnessDropThresholdMs;
        }

        char* end = nullptr;
        const double value = std::strtod(buffer, &end);
        if (end == buffer || value <= 0.0) {
            return kDefaultFreshnessDropThresholdMs;
        }

        return value;
    }();
    return thresholdMs;
}

bool DecodeJpegFrameToRgba(
    const std::vector<uint8_t>& jpeg,
    std::vector<uint8_t>& outRgba,
    uint32_t& outWidth,
    uint32_t& outHeight) {
    if (jpeg.empty()) {
        return false;
    }

    DirectX::TexMetadata metadata{};
    DirectX::ScratchImage decoded;
    HRESULT hr = DirectX::LoadFromWICMemory(
        jpeg.data(),
        jpeg.size(),
        DirectX::WIC_FLAGS_FORCE_RGB,
        &metadata,
        decoded);

    if (FAILED(hr)) {
        static uint32_t decodeFailLogCount = 0;
        if (decodeFailLogCount < 10) {
            OutputDebugStringA("[NetworkVideoReceiver] JPEG decode failed.\n");
            decodeFailLogCount++;
        }
        return false;
    }

    const DirectX::Image* image = decoded.GetImage(0, 0, 0);
    if (image == nullptr || image->pixels == nullptr ||
        image->width == 0 || image->height == 0) {
        return false;
    }

    DirectX::ScratchImage converted;
    if (image->format != DXGI_FORMAT_R8G8B8A8_UNORM) {
        hr = DirectX::Convert(
            *image,
            DXGI_FORMAT_R8G8B8A8_UNORM,
            DirectX::TEX_FILTER_DEFAULT,
            0.0f,
            converted);

        if (FAILED(hr)) {
            return false;
        }

        image = converted.GetImage(0, 0, 0);
        if (image == nullptr || image->pixels == nullptr) {
            return false;
        }
    }

    outWidth = static_cast<uint32_t>(image->width);
    outHeight = static_cast<uint32_t>(image->height);
    const size_t rowBytes = static_cast<size_t>(outWidth) * 4u;
    outRgba.resize(rowBytes * static_cast<size_t>(outHeight));

    for (uint32_t y = 0; y < outHeight; ++y) {
        std::memcpy(
            outRgba.data() + static_cast<size_t>(y) * rowBytes,
            image->pixels + static_cast<size_t>(y) * image->rowPitch,
            rowBytes);
    }

    return true;
}

double ElapsedMs(std::chrono::steady_clock::time_point start) {
    return std::chrono::duration<double, std::milli>(
        std::chrono::steady_clock::now() - start).count();
}

double AgeMs(uint64_t nowUs, uint64_t thenUs) {
    if (thenUs == 0 || nowUs < thenUs) {
        return 0.0;
    }

    return static_cast<double>(nowUs - thenUs) / 1000.0;
}

uint64_t NowMicroseconds() {
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count());
}

bool DecodeRawFrameToRgba(
    const CompletedFrame& frame,
    DecodedVideoFrame& outFrame) {
    RawFramePayloadHeader rawHeader{};
    if (!DecodeRawFramePayloadHeader(
            frame.data.data(),
            frame.data.size(),
            rawHeader)) {
        return false;
    }

    const size_t requiredBytes =
        static_cast<size_t>(rawHeader.width) *
        static_cast<size_t>(rawHeader.height) *
        4u;
    if (rawHeader.payloadBytes < requiredBytes ||
        kRawFramePayloadHeaderSize + requiredBytes > frame.data.size()) {
        return false;
    }

    const uint8_t* rgba =
        frame.data.data() + kRawFramePayloadHeaderSize;
    outFrame.frameId = frame.frameId;
    outFrame.streamId = frame.streamId;
    outFrame.width = rawHeader.width;
    outFrame.height = rawHeader.height;
    outFrame.sendTimeUs = frame.sendTimeUs;
    outFrame.receiveTimeUs = frame.receiveTimeUs;
    outFrame.decodedTimeUs = NowMicroseconds();
    outFrame.rgba.assign(rgba, rgba + requiredBytes);
    return true;
}

double FrameFreshnessAgeMs(uint64_t nowUs, uint64_t sendTimeUs, uint64_t receiveTimeUs) {
    if (sendTimeUs != 0 && nowUs >= sendTimeUs) {
        return AgeMs(nowUs, sendTimeUs);
    }

    return AgeMs(nowUs, receiveTimeUs);
}

double FrameFreshnessAgeMs(uint64_t nowUs, const CompletedFrame& frame) {
    return FrameFreshnessAgeMs(nowUs, frame.sendTimeUs, frame.receiveTimeUs);
}

double FrameFreshnessAgeMs(uint64_t nowUs, const DecodedVideoFrame& frame) {
    return FrameFreshnessAgeMs(nowUs, frame.sendTimeUs, frame.receiveTimeUs);
}

bool HasDecodedPayload(const DecodedVideoFrame& frame) {
    if (frame.format == DecodedVideoFrameFormat::Nv12) {
        return !frame.nv12Y.empty() &&
            !frame.nv12UV.empty() &&
            frame.nv12YPitch >= frame.width &&
            frame.nv12UVPitch >= frame.width;
    }

    return !frame.rgba.empty();
}

double EffectiveFreshnessDropThresholdMs(
    const NetworkStatsSnapshot& stats) {
    const double baseThresholdMs = FreshnessDropThresholdMs();
    if (stats.currentLatencyMs < kLatencyFreshnessPressureMs) {
        return baseThresholdMs;
    }

    double extraMs =
        (std::min)(
            kLatencyFreshnessMaxExtraMs,
            (stats.currentLatencyMs - kLatencyFreshnessPressureMs) * 0.5);
    if (stats.currentJitterMs >= 35.0) {
        extraMs =
            (std::min)(
                kLatencyFreshnessMaxExtraMs,
                extraMs + kLatencyFreshnessJitterExtraMs);
    }

    return baseThresholdMs + (std::max)(0.0, extraMs);
}

bool IsStaleFrame(double freshnessAgeMs, double thresholdMs) {
    return freshnessAgeMs > thresholdMs;
}

bool IsStaleFrame(double freshnessAgeMs) {
    return IsStaleFrame(freshnessAgeMs, FreshnessDropThresholdMs());
}

} // namespace

NetworkVideoReceiver::~NetworkVideoReceiver() {
    Stop();
}

bool NetworkVideoReceiver::Start(
    UdpReceiver* receiver,
    std::function<bool()> enabledProvider,
    std::function<void(const DecodedVideoFrame&)> observer,
    bool requireContiguousH264Frames) {
    Stop();

    if (receiver == nullptr) {
        return false;
    }

    {
        std::lock_guard<std::mutex> lock(mutex_);
        receiver_ = receiver;
        enabledProvider_ = std::move(enabledProvider);
        observer_ = std::move(observer);
        requireContiguousH264Frames_ = requireContiguousH264Frames;
        drainRequested_=false; drainComplete_=false;
        decodedFrameQueue_.clear();
        stats_ = {};
        stats_.startupActive = true;
        stats_.freshnessDropThresholdMs = FreshnessDropThresholdMs();
        hasJpegDecodeMs_ = false;
        hasInputFrameAgeMs_ = false;
        hasInputCameraFrameAgeMs_ = false;
        hasInputEncoderOutputAgeMs_ = false;
        lastFpsUpdateTimeUs_ = NowMicroseconds();
        decodedFramesAtLastFpsUpdate_ = 0;
        lastDecodePopTimeUs_ = 0;
        startupStartTimeUs_ = lastFpsUpdateTimeUs_;
    }

    running_.store(true);
    workerThread_ = std::thread(&NetworkVideoReceiver::DecodeLoop, this);
    return true;
}

void NetworkVideoReceiver::Stop() {
    running_.store(false);
    if (workerThread_.joinable()) {
        workerThread_.join();
    }

    std::lock_guard<std::mutex> lock(mutex_);
    receiver_ = nullptr;
    enabledProvider_ = {};
    observer_ = {};
    drainRequested_=false; drainComplete_=false;
    decodedFrameQueue_.clear();
}

bool NetworkVideoReceiver::IsRunning() const {
    return running_.load();
}

bool NetworkVideoReceiver::TryGetLatestFrame(DecodedVideoFrame& outFrame) {
    std::lock_guard<std::mutex> lock(mutex_);
    const uint64_t nowUs = NowMicroseconds();
    const double freshnessDropThresholdMs =
        stats_.freshnessDropThresholdMs > 0.0
        ? stats_.freshnessDropThresholdMs
        : FreshnessDropThresholdMs();
    while (!decodedFrameQueue_.empty()) {
        const DecodedVideoFrame& staleFrame =
            decodedFrameQueue_.front().frame;
        const double freshnessAgeMs =
            FrameFreshnessAgeMs(nowUs, staleFrame);
        if (!IsStaleFrame(freshnessAgeMs, freshnessDropThresholdMs)) {
            break;
        }
        const uint32_t staleFrameId = staleFrame.frameId;
        const uint32_t staleStreamId = staleFrame.streamId;
        decodedFrameQueue_.pop_front();
        stats_.freshnessDroppedFrames++;
        RecordDropLocked(
            "stale-before-upload",
            true,
            freshnessAgeMs,
            staleFrameId,
            staleStreamId,
            "decoded");
    }

    if (decodedFrameQueue_.empty()) {
        return false;
    }

    outFrame = std::move(decodedFrameQueue_.front().frame);
    decodedFrameQueue_.pop_front();
    RecordStartupFirstDisplayedLocked(nowUs);
    return true;
}

NetworkVideoReceiverStats NetworkVideoReceiver::GetStats() const {
    std::lock_guard<std::mutex> lock(mutex_);
    NetworkVideoReceiverStats stats = stats_;
    const bool hasQueuedFrame = !decodedFrameQueue_.empty();
    const PendingDecodedFrame* latestQueuedFrame =
        hasQueuedFrame ? &decodedFrameQueue_.back() : nullptr;
    stats.latestDecodedFrameAgeMs =
        latestQueuedFrame != nullptr
        ? AgeMs(NowMicroseconds(), latestQueuedFrame->storedTimeUs)
        : 0.0;
    const uint64_t nowUs = NowMicroseconds();
    stats.latestDecodedCameraFrameAgeMs =
        latestQueuedFrame != nullptr &&
        latestQueuedFrame->frame.cameraCaptureCompletedTimeUs != 0 &&
        nowUs >= latestQueuedFrame->frame.cameraCaptureCompletedTimeUs
        ? AgeMs(nowUs, latestQueuedFrame->frame.cameraCaptureCompletedTimeUs)
        : 0.0;
    stats.latestDecodedEncoderOutputAgeMs =
        latestQueuedFrame != nullptr &&
        latestQueuedFrame->frame.encoderOutputTimeUs != 0 &&
        nowUs >= latestQueuedFrame->frame.encoderOutputTimeUs
        ? AgeMs(nowUs, latestQueuedFrame->frame.encoderOutputTimeUs)
        : 0.0;
    if (stats.freshnessDropThresholdMs <= 0.0) {
        stats.freshnessDropThresholdMs = FreshnessDropThresholdMs();
    }
    if (startupStartTimeUs_ != 0 && nowUs >= startupStartTimeUs_) {
        stats.startupElapsedMs =
            static_cast<double>(nowUs - startupStartTimeUs_) / 1000.0;
    }
    return stats;
}

void NetworkVideoReceiver::DecodeLoop() {
    struct MediaRuntime {
        HRESULT com=CoInitializeEx(nullptr,COINIT_MULTITHREADED);
        HRESULT mf=SUCCEEDED(com)?MFStartup(MF_VERSION):E_FAIL;
        ~MediaRuntime(){if(SUCCEEDED(mf))MFShutdown();if(SUCCEEDED(com))CoUninitialize();}
    } runtime;
    if(FAILED(runtime.mf)) { std::lock_guard lock(mutex_);++stats_.decodeFailures;stats_.lastDropReason="decoder-media-runtime-init-failed";return; }
    H264CpuDecoder h264Decoder;
    h264Decoder.observer=traceObserver_;

    while (running_.load()) {
        UdpReceiver* receiver = nullptr;
        bool enabled = true;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            receiver = receiver_;
            if (enabledProvider_) {
                enabled = enabledProvider_();
            }
        }

        if (receiver == nullptr || !enabled) {
            {
                std::lock_guard<std::mutex> lock(mutex_);
                if (!decodedFrameQueue_.empty()) {
                    RecordDropLocked("receiver-disabled", true);
                }
                decodedFrameQueue_.clear();
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
            continue;
        }

        CompletedFrame frame{};
        if (!receiver->WaitPopFrame(frame, kCompletedFrameWaitTimeoutMs)) {
            if (drainRequested_.exchange(false)) {
                for (auto& output : h264Decoder.Drain()) {
                    output.decodedTimeUs=NowMicroseconds();
                    StoreDecodedFrame(std::move(output),0.0);
                    receiver->NotifyDecodeFrame();
                }
                drainComplete_=true;
            }
            {
                std::lock_guard<std::mutex> lock(mutex_);
                stats_.decodePopEmptyPolls++;
            }
            continue;
        }

        const uint64_t inputCheckUs = NowMicroseconds();
        if(traceObserver_)traceObserver_({"decode_dequeued",frame.frameId,frame.streamId,inputCheckUs,0,0,0,false,false,"completed_queue"});
        const double inputFrameAgeMs =
            FrameFreshnessAgeMs(inputCheckUs, frame);
        const NetworkStatsSnapshot receiverSnapshot = receiver->GetStats();
        const double freshnessDropThresholdMs =
            EffectiveFreshnessDropThresholdMs(receiverSnapshot);
        {
            std::lock_guard<std::mutex> lock(mutex_);
            stats_.freshnessDropThresholdMs = freshnessDropThresholdMs;
            stats_.decodePopSuccesses++;
            if (lastDecodePopTimeUs_ != 0 &&
                inputCheckUs >= lastDecodePopTimeUs_) {
                const double popGapMs =
                    static_cast<double>(
                        inputCheckUs - lastDecodePopTimeUs_) / 1000.0;
                stats_.decodeLoopLastPopGapMs = popGapMs;
                stats_.decodeLoopMaxPopGapMs =
                    (std::max)(stats_.decodeLoopMaxPopGapMs, popGapMs);
                if (stats_.startupActive) {
                    stats_.startupDecodeLoopMaxPopGapMs =
                        (std::max)(
                            stats_.startupDecodeLoopMaxPopGapMs,
                            popGapMs);
                }
                else if (popGapMs > stats_.steadyDecodeLoopMaxPopGapMs) {
                    stats_.steadyDecodeLoopMaxPopGapMs = popGapMs;
                    stats_.steadyDecodeLoopMaxPopGapAtMs =
                        startupStartTimeUs_ != 0 &&
                        inputCheckUs >= startupStartTimeUs_
                        ? static_cast<double>(
                            inputCheckUs - startupStartTimeUs_) / 1000.0
                        : 0.0;
                    stats_.steadyDecodeLoopMaxPopGapFrameId =
                        frame.frameId;
                    stats_.steadyDecodeLoopMaxPopGapStreamId =
                        frame.streamId;
                    stats_.steadyDecodeLoopMaxPopGapCodec =
                        ToString(frame.codecType);
                    stats_.steadyDecodeLoopMaxPopGapInputFrameAgeMs =
                        inputFrameAgeMs;
                    stats_.steadyDecodeLoopMaxPopGapDecodedQueueSize =
                        static_cast<uint32_t>(decodedFrameQueue_.size());
                    stats_.steadyDecodeLoopMaxPopGapCompletedQueueSize =
                        receiverSnapshot.completedQueueSize;
                    stats_.steadyDecodeLoopMaxPopGapCompletedQueuePopAgeMs =
                        receiverSnapshot.completedQueueLastPopAgeMs;
                    stats_.steadyDecodeLoopMaxPopGapCompletedQueuePushIntervalMs =
                        receiverSnapshot.completedQueueLastPushIntervalMs;
                    stats_.steadyDecodeLoopMaxPopGapArrivalRatio =
                        popGapMs > 0.0
                        ? receiverSnapshot.completedQueueLastPushIntervalMs /
                            popGapMs
                        : 0.0;
                    stats_.steadyDecodeLoopMaxPopGapReceiverJitterMs =
                        receiverSnapshot.currentJitterMs;
                    stats_.steadyDecodeLoopMaxPopGapReceiverLatencyMs =
                        receiverSnapshot.currentLatencyMs;
                    stats_.steadyDecodeLoopMaxPopGapClass =
                        ClassifySteadyPopGap(
                            popGapMs,
                            receiverSnapshot.completedQueueLastPushIntervalMs,
                            receiverSnapshot.completedQueueLastPopAgeMs,
                            receiverSnapshot.completedQueueSize,
                            static_cast<uint32_t>(decodedFrameQueue_.size()),
                            receiverSnapshot.currentJitterMs);
                }
            }
            lastDecodePopTimeUs_ = inputCheckUs;
        }

        UpdateInputFrameAge(inputFrameAgeMs);
        // The audited research path preserves the ordered AU stream and delivers
        // decoded pixels to its observer. Recognition/control owns its 200 ms
        // capture deadline; presentation freshness must not silently remove AUs.
        if (!requireContiguousH264Frames_ && IsStaleFrame(inputFrameAgeMs, freshnessDropThresholdMs)) {
            std::lock_guard<std::mutex> lock(mutex_);
            stats_.freshnessDroppedFrames++;
            RecordDropLocked(
                "stale-before-decode",
                true,
                inputFrameAgeMs,
                frame.frameId,
                frame.streamId,
                ToString(frame.codecType));
            continue;
        }

        const char* predecodeCoalesceReason = nullptr;
        if (ShouldPredecodeCoalesceFrame(
                frame,
                inputCheckUs,
                &predecodeCoalesceReason)) {
            RecordPredecodeCoalescedFrame(predecodeCoalesceReason);
            continue;
        }

        if (frame.codecType == CodecType::MJPEG) {
            std::vector<uint8_t> rgba;
            uint32_t width = 0;
            uint32_t height = 0;
            const auto decodeStart = std::chrono::steady_clock::now();
            if (!DecodeJpegFrameToRgba(frame.data, rgba, width, height)) {
                const double decodeMs = ElapsedMs(decodeStart);
                std::lock_guard<std::mutex> lock(mutex_);
                UpdateDecodeMs(decodeMs);
                stats_.decodeFailures++;
                RecordDropLocked("decode-failure", false);
                continue;
            }

            const double decodeMs = ElapsedMs(decodeStart);
            DecodedVideoFrame decodedFrame{};
            decodedFrame.frameId = frame.frameId;
            decodedFrame.streamId = frame.streamId;
            decodedFrame.width = width;
            decodedFrame.height = height;
            decodedFrame.sendTimeUs = frame.sendTimeUs;
            decodedFrame.receiveTimeUs = frame.receiveTimeUs;
            decodedFrame.decodedTimeUs = NowMicroseconds();
            decodedFrame.rgba = std::move(rgba);

            const double decodedFreshnessAgeMs =
                FrameFreshnessAgeMs(
                    decodedFrame.decodedTimeUs,
                    decodedFrame);
            if (IsStaleFrame(
                    decodedFreshnessAgeMs,
                    freshnessDropThresholdMs)) {
                std::lock_guard<std::mutex> lock(mutex_);
                stats_.freshnessDroppedFrames++;
                RecordDropLocked(
                    "stale-after-decode",
                    true,
                    decodedFreshnessAgeMs,
                    decodedFrame.frameId,
                    decodedFrame.streamId,
                    "MJPEG");
                continue;
            }

            StoreDecodedFrame(std::move(decodedFrame), decodeMs);
            receiver->NotifyDecodeFrame();
            continue;
        }

        if (frame.codecType == CodecType::H264) {
            H264AccessUnitPayloadHeader auHeader{};
            if (!DecodeH264AccessUnitPayloadHeader(
                    frame.data.data(),
                    frame.data.size(),
                    auHeader)) {
                TraceH264Receive(
                    frame.frameId,
                    0,
                    0,
                    false,
                    h264Decoder.HasSync(),
                    h264Decoder.HasSync(),
                    "HeaderFailure",
                    0,
                    0,
                    frame.data.size(),
                    "payload-header-failure");
                std::lock_guard<std::mutex> lock(mutex_);
                stats_.decodeFailures++;
                RecordH264AuInvalidLocked("payload-header-failure");
                if(traceObserver_)traceObserver_({"input_rejected",frame.frameId,frame.streamId,NowMicroseconds(),0,0,0,false,false,"payload_header_failure"});
                RecordDropLocked("h264-payload-header-failure", false);
                receiver->RequestKeyFrame(
                    frame.frameId,
                    "payload-header-failure");
                continue;
            }

            const H264AccessUnitValidation auValidation =
                ValidateH264AccessUnit(frame, auHeader);
            if (!auValidation.valid) {
                if(traceObserver_)traceObserver_({"input_rejected",frame.frameId,frame.streamId,NowMicroseconds(),auHeader.cameraCaptureCompletedTimeUs,0,0,false,false,auValidation.reason.c_str()});
                TraceH264Receive(
                    frame.frameId,
                    auHeader.frameId,
                    auHeader.flags,
                    false,
                    h264Decoder.HasSync(),
                    h264Decoder.HasSync(),
                    "AuInvalid",
                    auHeader.width,
                    auHeader.height,
                    auHeader.accessUnitBytes,
                    auValidation.reason.c_str());
                h264Decoder.MarkReferenceBroken();
                std::lock_guard<std::mutex> lock(mutex_);
                stats_.decodeFailures++;
                RecordH264AuInvalidLocked(auValidation.reason.c_str());
                RecordDropLocked("h264-au-invalid", false);
                receiver->RequestKeyFrame(
                    frame.frameId,
                    "au-invalid");
                continue;
            }

            const uint8_t* accessUnit =
                frame.data.data() + auHeader.headerBytes;
            const size_t accessUnitBytes = auHeader.accessUnitBytes;
            const uint64_t h264InputCheckUs = NowMicroseconds();
            if (auHeader.cameraCaptureCompletedTimeUs != 0 &&
                h264InputCheckUs >= auHeader.cameraCaptureCompletedTimeUs) {
                UpdateInputCameraFrameAge(
                    AgeMs(
                        h264InputCheckUs,
                        auHeader.cameraCaptureCompletedTimeUs));
            }
            if (auHeader.encoderOutputTimeUs != 0 &&
                h264InputCheckUs >= auHeader.encoderOutputTimeUs) {
                UpdateInputEncoderOutputAge(
                    AgeMs(h264InputCheckUs, auHeader.encoderOutputTimeUs));
            }
            const bool decoderSync = auValidation.decoderSync;
            if(traceObserver_)traceObserver_({"au_validated",frame.frameId,frame.streamId,NowMicroseconds(),auHeader.cameraCaptureCompletedTimeUs,0,0,decoderSync,false,"crc_nal_flags_valid"});
            const bool decoderWasSyncedBeforeInit = h264Decoder.HasSync();

            if (!h264Decoder.IsInitializedFor(
                    auHeader.width,
                    auHeader.height)) {
                if (!decoderSync ||
                    !h264Decoder.Initialize(
                        auHeader.width,
                        auHeader.height)) {
                    if(traceObserver_)traceObserver_({"input_rejected",frame.frameId,frame.streamId,NowMicroseconds(),auHeader.cameraCaptureCompletedTimeUs,0,0,decoderSync,false,!decoderSync?"awaiting_initial_idr":"decoder_init_failed"});
                    TraceH264Receive(
                        frame.frameId,
                        auHeader.frameId,
                        auHeader.flags,
                        decoderSync,
                        decoderWasSyncedBeforeInit,
                        h264Decoder.HasSync(),
                        !decoderSync ? "InitWaitIdr" : "InitFailed",
                        auHeader.width,
                        auHeader.height,
                        accessUnitBytes,
                        !decoderSync ? "init-wait-idr" : "init-failed");
                    std::lock_guard<std::mutex> lock(mutex_);
                    stats_.decodeQueueDroppedFrames++;
                    RecordDropLocked("h264-waiting-for-idr", true);
                    receiver->RequestKeyFrame(
                        frame.frameId,
                        "init-wait-idr");
                    continue;
                }
            }

            DecodedVideoFrame decodedFrame{};
            decodedFrame.frameId = frame.frameId;
            decodedFrame.streamId = frame.streamId;
            decodedFrame.width = auHeader.width;
            decodedFrame.height = auHeader.height;
            decodedFrame.sendTimeUs = frame.sendTimeUs;
            decodedFrame.receiveTimeUs = frame.receiveTimeUs;
            decodedFrame.cameraCaptureCompletedTimeUs =
                auHeader.cameraCaptureCompletedTimeUs;
            decodedFrame.encoderOutputTimeUs = auHeader.encoderOutputTimeUs;
            const auto decodeStart = std::chrono::steady_clock::now();
            const bool decoderWasSynced = h264Decoder.HasSync();
            const H264DecodeStatus decodeStatus = h264Decoder.Decode(
                accessUnit,
                accessUnitBytes,
                auHeader.ptsUs,
                decoderSync,
                decodedFrame,
                requireContiguousH264Frames_);
            const bool decoderHasSyncAfterDecode = h264Decoder.HasSync();
            if (decoderHasSyncAfterDecode) {
                std::lock_guard<std::mutex> lock(mutex_);
                RecordStartupDecoderSyncedLocked(NowMicroseconds());
            }

            if (decodeStatus == H264DecodeStatus::NeedMoreInput) {
                std::lock_guard<std::mutex> lock(mutex_);
                const bool shouldRequestKeyFrame =
                    !decoderSync &&
                    !decoderWasSynced &&
                    !decoderHasSyncAfterDecode;
                const bool initialSyncBuffered =
                    decoderSync &&
                    !decoderWasSynced &&
                    decoderHasSyncAfterDecode;
                TraceH264Receive(
                    frame.frameId,
                    auHeader.frameId,
                    auHeader.flags,
                    decoderSync,
                    decoderWasSynced,
                    decoderHasSyncAfterDecode,
                    ToString(decodeStatus),
                    auHeader.width,
                    auHeader.height,
                    accessUnitBytes,
                    initialSyncBuffered
                        ? "initial-sync-buffering"
                        : shouldRequestKeyFrame
                        ? "waiting-for-idr"
                        : "decoder-buffering");
                if (!initialSyncBuffered) {
                    RecordDropLocked(
                        shouldRequestKeyFrame
                            ? "h264-waiting-for-idr"
                            : "h264-decoder-buffering",
                        true);
                }
                if (shouldRequestKeyFrame) {
                    receiver->RequestKeyFrame(
                        frame.frameId,
                        "waiting-for-idr");
                }
                continue;
            }

            const double decodeMs = ElapsedMs(decodeStart);
            if (decodeStatus != H264DecodeStatus::Decoded ||
                !HasDecodedPayload(decodedFrame)) {
                if(traceObserver_)traceObserver_({"decoder_failed",frame.frameId,frame.streamId,NowMicroseconds(),auHeader.cameraCaptureCompletedTimeUs,0,0,decoderSync,false,"failed_or_empty_output"});
                TraceH264Receive(
                    frame.frameId,
                    auHeader.frameId,
                    auHeader.flags,
                    decoderSync,
                    decoderWasSynced,
                    decoderHasSyncAfterDecode,
                    !HasDecodedPayload(decodedFrame) ? "DecodedEmpty" : ToString(decodeStatus),
                    auHeader.width,
                    auHeader.height,
                    accessUnitBytes,
                    "decode-failure");
                std::lock_guard<std::mutex> lock(mutex_);
                UpdateDecodeMs(decodeMs);
                stats_.decodeFailures++;
                RecordDropLocked("h264-decode-failure", false);
                receiver->RequestKeyFrame(
                    frame.frameId,
                    "decode-failure");
                continue;
            }

            TraceH264Receive(
                frame.frameId,
                auHeader.frameId,
                auHeader.flags,
                decoderSync,
                decoderWasSynced,
                decoderHasSyncAfterDecode,
                ToString(decodeStatus),
                auHeader.width,
                auHeader.height,
                accessUnitBytes,
                "decoded",
                auHeader.ptsUs,
                decodedFrame.h264OutputSampleTimeValid,
                decodedFrame.h264OutputSampleTime100ns,
                decodedFrame.frameId,
                decodedFrame.cameraCaptureCompletedTimeUs,
                decodedFrame.h264MatchedSourcePtsUs,
                decodedFrame.h264IdentityMatched);

            decodedFrame.decodedTimeUs = NowMicroseconds();
            // Identity and capture timestamps have been resolved from output PTS.
            // Never replace them with the metadata of the current input AU.

            const double decodedFreshnessAgeMs =
                FrameFreshnessAgeMs(
                    decodedFrame.decodedTimeUs,
                    decodedFrame);
            if (!requireContiguousH264Frames_ && IsStaleFrame(
                    decodedFreshnessAgeMs,
                    freshnessDropThresholdMs)) {
                std::lock_guard<std::mutex> lock(mutex_);
                stats_.freshnessDroppedFrames++;
                RecordDropLocked(
                    "stale-after-h264-decode",
                    true,
                    decodedFreshnessAgeMs,
                    decodedFrame.frameId,
                    decodedFrame.streamId,
                    "H.264");
                receiver->RequestKeyFrame(
                    frame.frameId,
                    "stale-after-decode");
                continue;
            }

            StoreDecodedFrame(
                std::move(decodedFrame),
                decodeMs,
                decoderHasSyncAfterDecode);
            receiver->NotifyDecodeFrame();
            continue;
        }

        if (frame.codecType == CodecType::Raw) {
            DecodedVideoFrame decodedFrame{};
            if (!DecodeRawFrameToRgba(frame, decodedFrame)) {
                std::lock_guard<std::mutex> lock(mutex_);
                stats_.decodeFailures++;
                RecordDropLocked("raw-decode-failure", false);
                continue;
            }

            const double decodedFreshnessAgeMs =
                FrameFreshnessAgeMs(
                    decodedFrame.decodedTimeUs,
                    decodedFrame);
            if (IsStaleFrame(
                    decodedFreshnessAgeMs,
                    freshnessDropThresholdMs)) {
                std::lock_guard<std::mutex> lock(mutex_);
                stats_.freshnessDroppedFrames++;
                RecordDropLocked(
                    "stale-after-raw-decode",
                    true,
                    decodedFreshnessAgeMs,
                    decodedFrame.frameId,
                    decodedFrame.streamId,
                    "Raw");
                continue;
            }

            StoreDecodedFrame(std::move(decodedFrame), 0.0);
            receiver->NotifyDecodeFrame();
        }
    }
}

bool NetworkVideoReceiver::ShouldPredecodeCoalesceFrame(
    const CompletedFrame& frame,
    uint64_t,
    const char** outReason) const {
    if (outReason) {
        *outReason = nullptr;
    }

    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (decodedFrameQueue_.size() < kPredecodeCoalesceQueueThreshold) {
            return false;
        }
    }

    if (frame.codecType == CodecType::MJPEG ||
        frame.codecType == CodecType::Raw) {
        if (outReason) {
            *outReason = "predecode-coalesced-intra";
        }
        return true;
    }

    if (frame.codecType != CodecType::H264) {
        return false;
    }

    H264AccessUnitPayloadHeader auHeader{};
    if (!DecodeH264AccessUnitPayloadHeader(
            frame.data.data(),
            frame.data.size(),
            auHeader)) {
        return false;
    }

    const bool discardable =
        (auHeader.flags & H264AccessUnitFlag_Discardable) != 0;
    const bool decoderSync =
        (auHeader.flags & H264AccessUnitFlag_DecoderSync) != 0;
    if (!discardable || decoderSync) {
        return false;
    }

    if (outReason) {
        *outReason = "predecode-coalesced-h264-discardable";
    }
    return true;
}

void NetworkVideoReceiver::RecordPredecodeCoalescedFrame(const char* reason) {
    std::lock_guard<std::mutex> lock(mutex_);
    stats_.decodeQueueDroppedFrames++;
    RecordDropLocked(
        reason ? reason : "predecode-coalesced",
        true);
}

void NetworkVideoReceiver::StoreDecodedFrame(
    DecodedVideoFrame frame,
    double jpegDecodeMs,
    bool decoderSyncReady) {
    if(observer_) observer_(frame);
    std::lock_guard<std::mutex> lock(mutex_);
    UpdateDecodeMs(jpegDecodeMs);
    const uint64_t nowUs = NowMicroseconds();
    if (decoderSyncReady) {
        RecordStartupDecoderSyncedLocked(nowUs);
    }
    RecordStartupFirstDecodedLocked(nowUs);

    while (decodedFrameQueue_.size() >= kDecodedFrameQueueCapacity) {
        decodedFrameQueue_.pop_front();
        stats_.overwrittenFrames++;
        stats_.decodeRenderOverwriteFrames++;
        RecordDropLocked("render-queue-overflow", true);
    }

    PendingDecodedFrame queuedFrame{};
    queuedFrame.frame = std::move(frame);
    queuedFrame.storedTimeUs = nowUs;
    decodedFrameQueue_.push_back(std::move(queuedFrame));
    stats_.decodedFrames++;
    UpdateDecodeWorkerFpsLocked(decodedFrameQueue_.back().storedTimeUs);
}

void NetworkVideoReceiver::UpdateDecodeMs(double sampleMs) {
    constexpr double kAlpha = 0.20;
    if (!hasJpegDecodeMs_) {
        stats_.jpegDecodeMs = sampleMs;
        hasJpegDecodeMs_ = true;
        return;
    }

    stats_.jpegDecodeMs =
        stats_.jpegDecodeMs * (1.0 - kAlpha) + sampleMs * kAlpha;
}

void NetworkVideoReceiver::UpdateInputFrameAge(double sampleMs) {
    std::lock_guard<std::mutex> lock(mutex_);
    constexpr double kAlpha = 0.20;
    if (!hasInputFrameAgeMs_) {
        stats_.decodeInputFrameAgeMs = sampleMs;
        hasInputFrameAgeMs_ = true;
        return;
    }

    stats_.decodeInputFrameAgeMs =
        stats_.decodeInputFrameAgeMs * (1.0 - kAlpha) + sampleMs * kAlpha;
}

void NetworkVideoReceiver::UpdateInputCameraFrameAge(double sampleMs) {
    std::lock_guard<std::mutex> lock(mutex_);
    constexpr double kAlpha = 0.20;
    if (!hasInputCameraFrameAgeMs_) {
        stats_.decodeInputCameraFrameAgeMs = sampleMs;
        hasInputCameraFrameAgeMs_ = true;
        return;
    }

    stats_.decodeInputCameraFrameAgeMs =
        stats_.decodeInputCameraFrameAgeMs * (1.0 - kAlpha) +
        sampleMs * kAlpha;
}

void NetworkVideoReceiver::UpdateInputEncoderOutputAge(double sampleMs) {
    std::lock_guard<std::mutex> lock(mutex_);
    constexpr double kAlpha = 0.20;
    if (!hasInputEncoderOutputAgeMs_) {
        stats_.decodeInputEncoderOutputAgeMs = sampleMs;
        hasInputEncoderOutputAgeMs_ = true;
        return;
    }

    stats_.decodeInputEncoderOutputAgeMs =
        stats_.decodeInputEncoderOutputAgeMs * (1.0 - kAlpha) +
        sampleMs * kAlpha;
}

void NetworkVideoReceiver::UpdateDecodeWorkerFpsLocked(uint64_t nowUs) {
    if (lastFpsUpdateTimeUs_ == 0) {
        lastFpsUpdateTimeUs_ = nowUs;
        decodedFramesAtLastFpsUpdate_ = stats_.decodedFrames;
        return;
    }

    const uint64_t elapsedUs = nowUs - lastFpsUpdateTimeUs_;
    if (elapsedUs < 500000) {
        return;
    }

    const uint64_t frameDelta =
        stats_.decodedFrames - decodedFramesAtLastFpsUpdate_;
    const double elapsedSec = static_cast<double>(elapsedUs) / 1000000.0;
    if (elapsedSec > 0.0) {
        stats_.decodeWorkerFps =
            static_cast<double>(frameDelta) / elapsedSec;
    }

    decodedFramesAtLastFpsUpdate_ = stats_.decodedFrames;
    lastFpsUpdateTimeUs_ = nowUs;
}

void NetworkVideoReceiver::RecordStartupDecoderSyncedLocked(uint64_t nowUs) {
    if (stats_.startupDecoderSynced) {
        return;
    }

    stats_.startupDecoderSynced = true;
    if (startupStartTimeUs_ != 0 && nowUs >= startupStartTimeUs_) {
        stats_.startupDecoderSyncMs =
            static_cast<double>(nowUs - startupStartTimeUs_) / 1000.0;
    }
}

void NetworkVideoReceiver::RecordStartupFirstDecodedLocked(uint64_t nowUs) {
    if (stats_.startupFirstDecoded) {
        return;
    }

    stats_.startupFirstDecoded = true;
    if (startupStartTimeUs_ != 0 && nowUs >= startupStartTimeUs_) {
        stats_.startupFirstDecodedMs =
            static_cast<double>(nowUs - startupStartTimeUs_) / 1000.0;
    }
}

void NetworkVideoReceiver::RecordStartupFirstDisplayedLocked(uint64_t nowUs) {
    if (!stats_.startupFirstDisplayed) {
        stats_.startupFirstDisplayed = true;
        if (startupStartTimeUs_ != 0 && nowUs >= startupStartTimeUs_) {
            stats_.startupFirstDisplayedMs =
                static_cast<double>(nowUs - startupStartTimeUs_) / 1000.0;
        }
    }

    TryCompleteStartupLocked(nowUs);
}

void NetworkVideoReceiver::TryCompleteStartupLocked(uint64_t nowUs) {
    if (stats_.startupReady) {
        return;
    }

    if (!stats_.startupDecoderSynced ||
        !stats_.startupFirstDecoded ||
        !stats_.startupFirstDisplayed) {
        return;
    }

    stats_.startupReady = true;
    stats_.startupActive = false;
    if (startupStartTimeUs_ != 0 && nowUs >= startupStartTimeUs_) {
        stats_.startupReadyMs =
            static_cast<double>(nowUs - startupStartTimeUs_) / 1000.0;
    }

    if (!decodedFrameQueue_.empty()) {
        stats_.startupQueueFlushFrames += decodedFrameQueue_.size();
        decodedFrameQueue_.clear();
    }
}

void NetworkVideoReceiver::RecordDropLocked(
    const char* reason,
    bool queueDrop,
    double freshnessAgeMs,
    uint32_t frameId,
    uint32_t streamId,
    const char* codec) {
    if (queueDrop) {
        stats_.decodeQueueDroppedFrames++;
    }
    stats_.lastDropReason = reason != nullptr ? reason : "unknown";
    if (freshnessAgeMs >= 0.0) {
        stats_.lastFreshnessDropAgeMs = freshnessAgeMs;
        stats_.maxFreshnessDropAgeMs =
            (std::max)(stats_.maxFreshnessDropAgeMs, freshnessAgeMs);
        stats_.lastFreshnessDropFrameId = frameId;
        stats_.lastFreshnessDropStreamId = streamId;
        stats_.lastFreshnessDropCodec = codec != nullptr ? codec : "";
    }
}

void NetworkVideoReceiver::RecordH264AuInvalidLocked(const char* reason) {
    const std::string reasonText =
        reason != nullptr ? reason : "unknown";

    stats_.h264AuInvalidFrames++;
    stats_.h264AuLastInvalidReason = reasonText;

    if (reasonText == "crc-mismatch") {
        stats_.h264AuCrcMismatches++;
    }
    else if (reasonText == "payload-size-mismatch") {
        stats_.h264AuPayloadSizeMismatches++;
    }
    else if (reasonText == "nal-count-mismatch") {
        stats_.h264AuNalCountMismatches++;
    }
    else if (reasonText == "no-annexb-nals") {
        stats_.h264AuNoAnnexBNals++;
    }
    else if (reasonText == "idr-flag-mismatch") {
        stats_.h264AuIdrFlagMismatches++;
    }
    else if (reasonText == "sps-pps-flag-mismatch") {
        stats_.h264AuSpsPpsFlagMismatches++;
    }
    else if (reasonText == "sync-without-idr") {
        stats_.h264AuSyncWithoutIdr++;
    }
    else if (reasonText == "idr-without-sps-pps") {
        stats_.h264AuIdrWithoutSpsPps++;
    }
    else if (reasonText == "forbidden-zero-bit") {
        stats_.h264AuForbiddenZeroBit++;
    }
}

uint64_t NetworkVideoReceiver::NowMicroseconds() {
    using namespace std::chrono;
    return static_cast<uint64_t>(
        duration_cast<microseconds>(
            steady_clock::now().time_since_epoch()).count());
}

} // namespace net

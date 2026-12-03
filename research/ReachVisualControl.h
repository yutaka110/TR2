#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <deque>
#include <vector>

namespace reach {
// Receiver-owned values only. Deliberately no simulator/world header or pointer.
struct ReceivedLuma {
    const uint8_t* data=nullptr;
    size_t bytes=0;
    uint32_t width=640,height=360,pitch=640,frameId=0,streamId=0;
    uint64_t captureUs=0,receivedUs=0;
    bool identityMatched=false;
};
struct ImagePoint { double u=0,v=0; };
struct LandmarkDetection { uint32_t id=0;std::array<ImagePoint,4> corners{}; };
// Conditional geometric enclosure, not a statistical confidence interval.
// Assumes each measured corner coordinate is within 1 pixel of its projection.
struct PoseEnvelope {
    bool valid=false,domainClipped=false;
    uint32_t feasibleBins=0;
    double xMin=0,xMax=0,yMin=0,yMax=0,yawMin=0,yawMax=0;
    double positionErrorM=0,yawErrorRad=0;
};
PoseEnvelope BoundPlanarPose(const std::array<ImagePoint,4>& corners,double markerX,
    double estimatedX,double estimatedY,double estimatedYaw);
PoseEnvelope BoundRoutePose(const std::vector<LandmarkDetection>& landmarks,
    double estimatedX,double estimatedY,double estimatedYaw);
struct VisualObservation {
    uint32_t frameId=0,streamId=0;
    uint64_t captureUs=0,receivedUs=0;
    bool valid=false,speedValid=false;
    std::string reason="no_image";
    double x=0,y=0,yaw=0,speed=0,reprojectionRms=0,minSidePx=0;
    // INITIAL engineering allowances, not a confidence interval/safety guarantee.
    double positionErrorM=0,yawErrorRad=0;
    PoseEnvelope envelope;
    std::array<ImagePoint,4> corners{};
    std::vector<LandmarkDetection> landmarks;
    std::vector<LandmarkDetection> rejectedLandmarks;
};
// Image-only history gate. No simulator pose or controller command is available.
class VisualHistoryGate {
public:
    bool Accept(const VisualObservation& candidate);
    void Clear() { history_.clear(); }
private:
    std::deque<VisualObservation> history_;
};
// A lone estimate after a visual outage cannot establish a fresh motion track.
class VisualReacquisitionGate {
public:
    bool Accept(const VisualObservation& candidate,const VisualObservation& previous);
    void Clear(){pending_={};}
private:
    VisualObservation pending_;
};
class MarkerRecognizer {
public:
    explicit MarkerRecognizer(const std::string& task,bool routeLandmarks=false);
    VisualObservation Process(const ReceivedLuma& image);
    static std::string ModelJson(bool routeLandmarks=false);
private:
    double markerX_;
    bool routeLandmarks_=false;
    VisualObservation previous_;
    VisualHistoryGate history_;
    VisualReacquisitionGate reacquisition_;
    uint32_t stream_=0,lastFrame_=0;
    uint64_t lastCapture_=0;
};
struct MotionCommand {
    uint64_t sequence=0,generatedUs=0,validUntilUs=0,sourceCaptureUs=0;
    uint32_t sourceFrameId=0,sourceStreamId=0;
    double v=0,w=0,ageMs=0,distanceM=0,wallMarginM=0;
    // Local diagnostics at command generation time; not RCMD wire fields.
    bool uncertaintyPropagated=false;
    double positionAllowanceM=0,yawAllowanceRad=0,lateralAllowanceM=0,stoppingLateralM=0;
    std::string state="OBSERVE",reason="no_image";
    bool estimatedComplete=false;
    // Local audit only; not part of the RCMD wire representation.
    bool observationUsed=false;
};
class RemoteTaskController {
public:
    RemoteTaskController(const std::string& task,double corridorWidth);
    MotionCommand Update(const VisualObservation& observation,uint64_t nowUs);
private:
    bool corridor_,align_=false;
    double goalX_,corridorWidth_;
    uint64_t sequence_=0,lastNow_=0,lastCapture_=0;
    uint32_t stream_=0,lastFrame_=0;
};
}

#include "../research/ReachVisualControl.h"
#include <array>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

int main(int argc,char**argv){
    try{
        int checks=0;auto check=[&](bool ok,const char*message){++checks;if(!ok)throw std::runtime_error(message);};
        const double pi=3.14159265358979323846,f=640/(2*std::tan(35*pi/180));
        auto project=[&](double lateral,double depth,double yaw){std::array<reach::ImagePoint,4> points{};
            for(int i=0;i<4;++i){double x=i==0||i==3?-.12:.12,y=i<2?-.12:.12,z=depth-std::sin(yaw)*x;points[i]={320+f*(lateral+std::cos(yaw)*x)/z,180+f*y/z};}return points;};
        int valid=0,wide=0,precise=0;
        const auto start=std::chrono::steady_clock::now();
        for(double depth:{.5,.75,1.5,2.7,3.9,6.})for(double yaw:{-.8,-.4,0.,.4,.8})for(double lateral:{-.1,0.,.1})for(int pattern=0;pattern<256;++pattern){
            auto corners=project(lateral,depth,yaw);
            for(int i=0;i<4;++i){corners[i].u+=(pattern&(1<<(2*i)))?.999:-.999;corners[i].v+=(pattern&(1<<(2*i+1)))?.999:-.999;}
            const double x=4-std::sin(yaw)*lateral-std::cos(yaw)*(depth+.1),y=std::cos(yaw)*lateral-std::sin(yaw)*(depth+.1);
            auto bound=reach::BoundPlanarPose(corners,4,x,y,yaw);
            if(!bound.valid){check(bound.domainClipped,"known in-bound projection must be enclosed or domain-rejected");continue;}
            ++valid;check(x>=bound.xMin&&x<=bound.xMax&&y>=bound.yMin&&y<=bound.yMax&&yaw>=bound.yawMin-1e-10&&yaw<=bound.yawMax+1e-10,"interval enclosure must contain generating pose under bounded independent pixel errors");
            if(bound.positionErrorM>.25)++wide;else ++precise;
        }
        auto near=reach::BoundPlanarPose(project(0,.7,0),4,3.2,0,0);
        auto far=reach::BoundPlanarPose(project(0,3.9,0),4,0,0,0);
        check(near.valid&&near.positionErrorM<.25,"useful near-marker precision remains available");
        check(far.valid&&far.positionErrorM>.25,"zero residual distant projection still has nonzero large uncertainty");
        auto invalid=project(0,2,0);invalid[0].u=std::nan("");check(!reach::BoundPlanarPose(invalid,4,0,0,0).valid,"nonfinite corners rejected");
        reach::VisualObservation observation;observation.valid=true;observation.frameId=1;observation.streamId=1;observation.captureUs=1000000;observation.receivedUs=1001000;
        observation.positionErrorM=far.positionErrorM;observation.yawErrorRad=far.yawErrorRad;
        reach::RemoteTaskController control("T1",.75);auto command=control.Update(observation,1001000);
        check(command.v==0&&command.w==0&&command.reason=="uncertainty_stop","unobservable pose uses existing stopping thresholds");
        observation.x=3.2;observation.positionErrorM=near.positionErrorM;observation.yawErrorRad=near.yawErrorRad;
        auto nearCommand=control.Update(observation,1001001);check(nearCommand.v>0,"near-marker enclosure retains a useful moving control state");
        if(argc==3){
            std::ifstream input(argv[1]);std::ofstream output(argv[2]);output.precision(15);
            if(!input||!output)throw std::runtime_error("replay files unavailable");
            std::string line;std::getline(input,line);
            output<<"id,enclosure_valid,domain_clipped,feasible_bins,position_allowance,yaw_allowance,x_min,x_max,y_min,y_max,yaw_min,yaw_max\n";
            while(std::getline(input,line)){std::stringstream stream(line);std::vector<std::string> values;std::string value;while(std::getline(stream,value,','))values.push_back(value);
                if(values.size()!=13)throw std::runtime_error("invalid replay columns");
                std::array<reach::ImagePoint,4> corners;for(int i=0;i<4;++i)corners[i]={std::stod(values[5+2*i]),std::stod(values[6+2*i])};
                auto b=reach::BoundPlanarPose(corners,std::stod(values[1]),std::stod(values[2]),std::stod(values[3]),std::stod(values[4]));
                output<<values[0]<<','<<b.valid<<','<<b.domainClipped<<','<<b.feasibleBins<<','<<b.positionErrorM<<','<<b.yawErrorRad<<','<<b.xMin<<','<<b.xMax<<','<<b.yMin<<','<<b.yMax<<','<<b.yawMin<<','<<b.yawMax<<'\n';}
        }
        const auto us=std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now()-start).count();
        std::cout<<"{\"passed\":true,\"checks\":"<<checks<<",\"synthetic_enclosed\":"<<valid<<",\"synthetic_wide\":"<<wide<<",\"synthetic_precise\":"<<precise<<",\"elapsed_us\":"<<us<<"}\n";
        return 0;
    }catch(const std::exception&e){std::cerr<<e.what()<<'\n';return 1;}
}

#include "../research/ReachVisualControl.h"
#include "../research/ReachRobotWorld.h"
#include "../research/ReachLandmarks.h"
#include <algorithm>
#include <cmath>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>

int main(int argc,char**argv){
    int checks=0;auto check=[&](bool ok,const char*message){++checks;if(!ok)throw std::runtime_error(message);};
    try{
        using namespace reach;const double pi=3.14159265358979323846,f=640/(2*std::tan(35*pi/180));
        std::ofstream log(argc>1?argv[1]:"route_calibration.csv");log.precision(12);
        log<<"task,y,yaw,sample,true_x,true_y,true_yaw,valid,reason,markers,x,y_est,yaw_est,error,allowance,yaw_allowance\n";
        double maximumError=0,maximumAllowance=0;int accepted=0;
        for(std::string task:{"T1","T2"})for(double y:{-1.,0.,1.})for(double yaw:{-1.,0.,1.}){
            RobotWorld world(task,y*(task=="T1"?.05:.15),yaw*(task=="T1"?5:10)*pi/180,.75,true);MarkerRecognizer recognizer(task,true);
            for(int sample=0;sample<4;++sample){if(sample){world.Command(.15,0);for(int i=0;i<400;++i)world.Step(.01);}
                auto pixels=world.CaptureNv12(2*sample+1,5);const uint64_t time=1000000+sample*4000000;
                auto first=recognizer.Process({pixels.data(),pixels.size(),640,360,640,uint32_t(2*sample+1),5,time,time,true});
                auto o=recognizer.Process({pixels.data(),pixels.size(),640,360,640,uint32_t(2*sample+2),5,time+33333,time+33333,true});const auto&t=world.Truth();
                double error=std::hypot(o.x-t.x,o.y-t.y);if(o.valid){maximumError=std::max(maximumError,error);maximumAllowance=std::max(maximumAllowance,o.positionErrorM);}accepted+=o.valid;
                log<<task<<','<<y<<','<<yaw<<','<<sample<<','<<t.x<<','<<t.y<<','<<t.yaw<<','<<o.valid<<','<<o.reason<<','<<o.landmarks.size()<<','<<o.x<<','<<o.y<<','<<o.yaw<<','<<error<<','<<o.positionErrorM<<','<<o.yawErrorRad<<'\n';log.flush();
                if(!o.valid){check(sample>0&&std::abs(t.y)>.2,"in-route calibration rejected");RemoteTaskController stop(task,.75);auto c=stop.Update(o,time+33333);check(c.v==0&&c.w==0,"off-route missing geometry stops");continue;}
                check(o.valid,"route calibration rejected");check(!first.valid&&first.reason=="pose_reacquiring","route reacquisition requires confirmation");
                check(error<=o.positionErrorM&&std::abs(o.yaw-t.yaw)<=o.yawErrorRad,"route calibration exceeds allowance");
                check(error<.01,"route calibration point estimate inaccurate");
            }
        }
        // The uncertainty function sees only known marker IDs and measured corners.
        int synthetic=0;for(double x:{0.,.7,1.4,2.1,2.8,3.25})for(double y:{-.15,0.,.15})for(double yaw:{-.17,0.,.17})for(int pattern=0;pattern<64;++pattern){
            std::vector<LandmarkDetection> detections;
            for(uint32_t id=0;id<RouteLandmarks.size();++id){auto&m=RouteLandmarks[id];LandmarkDetection d;d.id=id;bool visible=true;
                for(int i=0;i<4;++i){double wx=m.x-x,wy=m.y+(i==0||i==3?m.side/2:-m.side/2)-y,wz=m.z-.35+(i<2?m.side/2:-m.side/2);
                    double z=std::cos(yaw)*wx+std::sin(yaw)*wy-.1;
                    d.corners[i]={320+f*(std::sin(yaw)*wx-std::cos(yaw)*wy)/z,180-f*wz/z};
                    d.corners[i].u+=((pattern>>(i%6))&1)?.999:-.999;d.corners[i].v+=((pattern>>((i+2)%6))&1)?.999:-.999;
                    visible&=z>.2&&d.corners[i].u>2&&d.corners[i].u<638&&d.corners[i].v>42&&d.corners[i].v<358;}
                if(visible)detections.push_back(d);
            }
            if(detections.size()<2)continue;
            const auto e=BoundRoutePose(detections,x,y,yaw);check(e.valid,"synthetic route enclosure empty");
            check(x>=e.xMin&&x<=e.xMax&&y>=e.yMin&&y<=e.yMax&&yaw>=e.yawMin-1e-9&&yaw<=e.yawMax+1e-9,"synthetic truth outside route enclosure");++synthetic;
            if(pattern==0){auto duplicate=detections;duplicate.push_back(detections.front());check(!BoundRoutePose(duplicate,x,y,yaw).valid,"duplicate ID must not be counted as independent geometry");
                check(!BoundRoutePose({detections.front()},x,y,yaw).valid,"one marker cannot certify route geometry");}
        }
        RobotWorld initial("T1",.05,5*pi/180,.75,true);MarkerRecognizer detector("T1",true);auto pixels=initial.CaptureNv12(1,9);
        detector.Process({pixels.data(),pixels.size(),640,360,640,1,9,1000000,1000000,true});auto o=detector.Process({pixels.data(),pixels.size(),640,360,640,2,9,1033333,1033333,true});
        RemoteTaskController control("T1",.75);auto command=control.Update(o,1050000);check(command.v>0,"worst T1 initial pose must be movable under unchanged margin");
        auto after=detector.Process({pixels.data(),pixels.size(),640,360,640,3,9,8000000,8000000,true});check(!after.valid&&after.reason=="pose_reacquiring","outage first image cannot reuse stale confidence");
        command=control.Update(after,8000000);check(command.v==0&&command.w==0,"unconfirmed reacquisition stops");
        std::fill(pixels.begin()+40*640,pixels.begin()+360*640,uint8_t{180});after=detector.Process({pixels.data(),pixels.size(),640,360,640,4,9,8033333,8033333,true});check(!after.valid,"blank pixels cannot use public map as pose oracle");
        int driveSuccess=0;
        if(argc>2){std::ofstream drive(argv[2]);drive.precision(12);drive<<"task,initial_y,initial_yaw,tick,x,y,yaw,v,valid,reason,position_allowance,command_reason\n";
            std::ofstream details(std::string(argv[2])+".landmarks.csv");details.precision(12);details<<"task,initial_y,initial_yaw,tick,x,y,yaw,valid,reason,id,tl_u,tl_v,tr_u,tr_v,br_u,br_v,bl_u,bl_v\n";
            for(std::string task:{"T1","T2"})for(double y:{-1.,0.,1.})for(double yaw:{-1.,0.,1.}){
                const double iy=y*(task=="T1"?.05:.15),ia=yaw*(task=="T1"?5:10)*pi/180;
                RobotWorld world(task,iy,ia,.75,true);MarkerRecognizer recognizer(task,true);RemoteTaskController controller(task,.75);VisualObservation obs;uint32_t frame=0;
                for(int tick=0;tick<6000&&!world.Truth().success;++tick){const uint64_t time=1000000+uint64_t(tick)*10000;
                    if(tick%10==0){auto image=world.CaptureNv12(++frame,10);obs=recognizer.Process({image.data(),image.size(),640,360,640,frame,10,time,time,true});
                        const auto&t=world.Truth();for(const auto&d:obs.landmarks){details<<task<<','<<iy<<','<<ia<<','<<tick<<','<<t.x<<','<<t.y<<','<<t.yaw<<','<<obs.valid<<','<<obs.reason<<','<<d.id;for(auto corner:d.corners)details<<','<<corner.u<<','<<corner.v;details<<'\n';}
                        if(obs.valid){const auto&t=world.Truth();check(std::hypot(obs.x-t.x,obs.y-t.y)<=obs.positionErrorM&&std::abs(obs.yaw-t.yaw)<=obs.yawErrorRad,"moving pose exceeds envelope");}}
                    if(tick%5==0){auto c=controller.Update(obs,time);world.Command(c.v,c.w);const auto&t=world.Truth();drive<<task<<','<<iy<<','<<ia<<','<<tick<<','<<t.x<<','<<t.y<<','<<t.yaw<<','<<t.v<<','<<obs.valid<<','<<obs.reason<<','<<obs.positionErrorM<<','<<c.reason<<'\n';}
                    world.Step(.01);
                }
                drive.flush();details.flush();std::cout<<"DRIVE "<<task<<' '<<iy<<' '<<ia<<" success="<<world.Truth().success<<" x="<<world.Truth().x<<" y="<<world.Truth().y<<'\n'<<std::flush;
                check(world.Truth().success&&!world.Truth().collision,"uncompressed closed-loop route did not finish");++driveSuccess;
            }
        }
        std::cout<<"{\"passed\":true,\"checks\":"<<checks<<",\"calibration\":"<<accepted<<",\"synthetic\":"<<synthetic<<",\"uncompressed_drive_success\":"<<driveSuccess<<",\"max_position_error\":"<<maximumError<<",\"max_allowance\":"<<maximumAllowance<<"}\n";return 0;
    }catch(const std::exception&e){std::cerr<<"FAIL after "<<checks<<": "<<e.what()<<'\n';return 1;}
}

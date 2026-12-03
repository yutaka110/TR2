#include "../research/ReachVisualControl.h"
#include <algorithm>
#include <cmath>
#include <iostream>
#include <stdexcept>
#include <string>

int main(int argc,char**argv){
    const bool fixed=argc>1&&std::string(argv[1])=="--expect-fixed";
    int checks=0;auto check=[&](bool v,const char*m){++checks;if(!v)throw std::runtime_error(m);};
    try{
        reach::VisualObservation o;o.valid=true;o.frameId=o.streamId=1;o.captureUs=1000000;o.receivedUs=1000001;
        o.positionErrorM=.01;o.yawErrorRad=.25;
        reach::RemoteTaskController heading("T2",.75);auto c=heading.Update(o,1100000);
        const bool yawStop=c.v==0&&c.w==0&&c.reason=="uncertainty_stop";
        check(yawStop==fixed,"age-expanded heading limit counterexample");
        o.y=.12;o.yawErrorRad=.2;
        reach::RemoteTaskController wall("T1",.75);c=wall.Update(o,1000001);
        double trueY=o.y+o.positionErrorM,angle=.2;
        constexpr double dt=.00001;
        for(int i=0;i<60000;++i){double t=(i+.5)*dt;
            double v=t<.1?.3:std::max(0.,.3-.6*(t-.1));
            double w=t<.1?.8:std::max(0.,.8-1.6*(t-.1));
            trueY+=v*std::sin(angle+w*dt/2)*dt;angle+=w*dt;}
        const double actualMargin=.375-.2-trueY;
        check(actualMargin<.02,"counterexample must violate reserved wall clearance");
        check((c.wallMarginM<=actualMargin+1e-8)==fixed,"reported wall reserve must cover feasible turning/braking");
        check((c.v==0&&c.reason=="wall_margin_stop")==fixed,"uncertain-heading wall stop");
        const double reported=c.wallMarginM;
        int trajectories=0;
        if(fixed)for(uint64_t ageUs:{0ULL,33333ULL,100000ULL,200000ULL})for(double yaw:{-.8,-.1,0.,.1,.8})
            for(double uncertainty:{0.,.02,.15,.25})for(double sign:{-1.,1.})for(double omega:{-.8,0.,.8}){
                o.y=.12;o.yaw=yaw;o.yawErrorRad=uncertainty;o.receivedUs=o.captureUs;
                reach::RemoteTaskController trial("T1",.75);c=trial.Update(o,o.captureUs+ageUs);
                check(c.uncertaintyPropagated,"fresh observation must carry time-qualified uncertainty");
                double x=0,y=o.y+sign*.01,a=yaw+sign*uncertainty;
                auto advance=[&](double duration,bool brake){
                    for(double t=0;t<duration;){const double h=std::min(.0001,duration-t),mid=t+h/2;
                        double v=brake?std::max(0.,.3-.6*mid):.3;
                        double w=brake?omega*std::max(0.,1-mid/.5):omega;
                        x+=v*std::cos(a+w*h/2)*h;y+=v*std::sin(a+w*h/2)*h;a+=w*h;t+=h;}
                };
                advance(ageUs/1e6,false);
                check(std::hypot(x,y-o.y)<=c.positionAllowanceM+1e-8,"current position outside propagated enclosure");
                check(std::abs(a-yaw)<=c.yawAllowanceRad+1e-8,"current yaw outside propagated enclosure");
                check(std::abs(y-o.y)<=c.lateralAllowanceM+1e-8,"current lateral displacement outside enclosure");
                const double atCommandY=y;
                advance(.1,false);advance(.5,true);
                check(std::abs(y-atCommandY)<=c.stoppingLateralM+1e-8,"pending/braking displacement outside enclosure");
                if(c.reason!="uncertainty_stop")check(c.wallMarginM<=.375-.2-std::abs(y)+1e-8,"wall reserve overestimated");
                ++trajectories;
            }
        std::cout<<"{\"fixed\":"<<(fixed?"true":"false")<<",\"checks\":"<<checks<<",\"yaw_stop\":"<<(yawStop?"true":"false")
            <<",\"reported_wall_margin_m\":"<<reported<<",\"feasible_wall_margin_m\":"<<actualMargin<<",\"trajectories\":"<<trajectories<<"}\n";
        return 0;
    }catch(const std::exception&e){std::cerr<<"FAIL after "<<checks<<": "<<e.what()<<'\n';return 1;}
}

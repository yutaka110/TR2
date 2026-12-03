// E048 fixed-input probe. Uses the production controller without sockets/codec/world.
#include "../research/ReachSenderControl.h"
#include <fstream>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
int main(int argc,char** argv) { try {
    if(argc!=2) throw std::runtime_error("expected frozen input CSV");
    std::ifstream f(argv[1]); if(!f) throw std::runtime_error("input unavailable");
    reach::SenderCongestion oldClock(3500000,false),newClock(3500000,true);
    constexpr uint64_t origin=1000000;
    oldClock.Update(origin,0);newClock.Update(origin,0);
    std::cout<<"at_us,mode,before_bps,after_bps,review_after_us,pressure_us,changed_us,preserved,loss,silence\n";
    std::string line;std::getline(f,line);
    while(std::getline(f,line)) {
        for(auto& c:line)if(c==',')c=' ';
        std::istringstream row(line);uint64_t at,bytes;int samples,missing,fresh;
        if(!(row>>at>>bytes>>samples>>missing>>fresh))throw std::runtime_error("bad fixture row");
        for(int mode=0;mode<2;++mode){
            auto& control=mode?newClock:oldClock;
            for(int i=0;i<samples;++i)control.Observe(origin+at-1,i<missing);
            if(fresh)control.Touch(origin+at-1);
            auto s=control.Update(origin+at,bytes);
            if(!s.updated)throw std::runtime_error("fixture must advance by 200ms");
            std::cout<<at<<','<<mode<<','<<s.before<<','<<s.after<<','<<s.reviewAfter-origin<<','
                <<(s.lastPressure?s.lastPressure-origin:0)<<','<<(s.lastRateChange?s.lastRateChange-origin:0)<<','
                <<s.preservedReview<<','<<s.loss<<','<<s.silence<<'\n';
        }
    }
    return 0;
} catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;} }

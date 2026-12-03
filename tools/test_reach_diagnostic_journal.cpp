#include "../network/DiagnosticJournal.h"
#include <thread>
#include <sstream>
#include <set>
int main(int argc,char** argv){try{
    if(argc!=2)throw std::runtime_error("output directory required");
    const std::filesystem::path root=argv[1];std::filesystem::create_directories(root);
    int checks=0;auto check=[&](bool ok){++checks;if(!ok)throw std::runtime_error("journal test "+std::to_string(checks));};
    std::stringbuf sink;net::DiagnosticFile log(&sink);net::DiagnosticScope scope;
    log<<"legacy\n";check(sink.str()=="legacy\n");sink.str("");scope.Start();
    net::DiagnosticFile file;file.open(root/"deferred.txt");file<<"complete evidence\n"<<std::flush;
    check(!std::filesystem::exists(root/"deferred.txt"));
    std::vector<std::thread> workers;
    for(int t=0;t<4;++t)workers.emplace_back([&,t]{for(int i=0;i<1000;++i)std::osyncstream(log)<<t<<','<<i<<'\n';});
    for(auto& w:workers)w.join();log.flush();check(sink.str().empty());
    scope.Finish(root/"journal_1.json");
    std::istringstream rows(sink.str());std::set<std::string> unique;std::string row;int count=0;while(std::getline(rows,row)){unique.insert(row);++count;}
    check(count==4000&&unique.size()==4000);check(std::filesystem::exists(root/"deferred.txt"));
    sink.str("");scope.Start();log<<"second session\n";check(sink.str().empty());scope.Finish(root/"journal_2.json");check(sink.str()=="second session\n");
    // A sink that refuses writes cannot interfere with producers; finalization fails.
    struct FailingSink:std::streambuf{int calls=0;std::streamsize xsputn(const char*,std::streamsize)override{++calls;return 0;}} failing;
    {net::DiagnosticFile blocked(&failing);net::DiagnosticScope s;s.Start();blocked<<"record"<<std::flush;check(failing.calls==0);bool rejected=false;try{s.Finish(root/"unexpected.json");}catch(...){rejected=true;}check(rejected&&failing.calls==1);}
    // Bounded memory overflow is reported, never a successful research run.
    std::stringbuf smallSink;net::DiagnosticBuffer small(&smallSink,8);std::ostream smallLog(&small);net::DiagnosticScope s;s.Start();smallLog<<"12345678"<<"overflow";check(smallSink.str().empty());bool rejected=false;try{s.Finish(root/"overflow.json");}catch(...){rejected=true;}check(rejected&&smallSink.str()=="12345678");
    check(!net::DiagnosticsDeferred());std::cout<<"{\"passed\":true,\"checks\":"<<checks<<"}\n";return 0;
}catch(const std::exception& e){std::cerr<<e.what();return 1;}}

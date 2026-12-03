#pragma once
#include <atomic>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <mutex>
#include <streambuf>
#include <syncstream>
#include <vector>
#include <algorithm>
#include <stdexcept>

namespace net {
// Research owns the scope; normal operation still streams diagnostics immediately.
// No filesystem call (including open/flush) is made by a producer in this scope.
class DiagnosticBuffer;
struct DiagnosticRegistry {
    std::atomic<bool> deferred{false};
    std::mutex mutex;
    std::vector<DiagnosticBuffer*> buffers;
};
inline DiagnosticRegistry& DiagnosticRegistryInstance(){static auto* r=new DiagnosticRegistry;return *r;}
inline bool DiagnosticsDeferred(){return DiagnosticRegistryInstance().deferred.load();}
class DiagnosticBuffer:public std::streambuf {
    static constexpr size_t Chunk=65536;
    std::mutex mutex_;
    std::vector<std::unique_ptr<char[]>> chunks_;
    size_t size_=0,limit_,total_=0,peak_=0,rejected_=0;
    std::filesystem::path path_;
    std::ios::openmode mode_=std::ios::out;
    std::filebuf file_;
    std::streambuf* fallback_=nullptr;
    bool requested_=false,opened_=false;
    std::streambuf* Sink(){
        if(fallback_)return fallback_;
        if(!requested_)throw std::runtime_error("diagnostic destination not configured");
        if(!file_.is_open()){
            if(!path_.parent_path().empty())std::filesystem::create_directories(path_.parent_path());
            if(!file_.open(path_,(opened_?std::ios::out|std::ios::app:mode_)|std::ios::binary))throw std::runtime_error("diagnostic open failed");
            opened_=true;
        }
        return &file_;
    }
protected:
    std::streamsize xsputn(const char* p,std::streamsize n)override{
        std::lock_guard lock(mutex_);
        if(!DiagnosticsDeferred())return Sink()->sputn(p,n);
        if(n<0||static_cast<size_t>(n)>limit_-size_){++rejected_;return n;} // detected by Finish; never silently certify lost evidence
        auto remaining=static_cast<size_t>(n);
        // Allocation failure must also invalidate the evidence, rather than only
        // setting an ostream badbit which a legacy diagnostic caller may ignore.
        try{const auto needed=(size_+remaining+Chunk-1)/Chunk;while(chunks_.size()<needed)chunks_.push_back(std::make_unique<char[]>(Chunk));}
        catch(...){++rejected_;return n;}
        total_+=remaining;
        while(remaining){const auto index=size_/Chunk,offset=size_%Chunk;if(index==chunks_.size())chunks_.push_back(std::make_unique<char[]>(Chunk));
            const auto count=(std::min)(remaining,Chunk-offset);std::copy_n(p,count,chunks_[index].get()+offset);size_+=count;p+=count;remaining-=count;}
        peak_=(std::max)(peak_,size_);return n;
    }
    int_type overflow(int_type c)override{if(traits_type::eq_int_type(c,traits_type::eof()))return traits_type::not_eof(c);const char ch=traits_type::to_char_type(c);return xsputn(&ch,1)==1?c:traits_type::eof();}
    int sync()override{std::lock_guard lock(mutex_);return DiagnosticsDeferred()?0:Sink()->pubsync();}
public:
    explicit DiagnosticBuffer(std::streambuf* fallback=nullptr,size_t limit=16*1024*1024):limit_(limit),fallback_(fallback){auto& r=DiagnosticRegistryInstance();std::lock_guard lock(r.mutex);r.buffers.push_back(this);}
    ~DiagnosticBuffer(){try{Drain();}catch(...){}auto& r=DiagnosticRegistryInstance();std::lock_guard lock(r.mutex);std::erase(r.buffers,this);}
    void Open(const std::filesystem::path& p,std::ios::openmode m){std::lock_guard lock(mutex_);path_=p;mode_=m;requested_=true;if(!DiagnosticsDeferred())Sink();}
    bool IsOpen()const{return requested_||fallback_;}
    void ResetMetrics(){std::lock_guard lock(mutex_);if(size_)throw std::runtime_error("undrained diagnostic journal");total_=peak_=rejected_=0;}
    void Drain(){std::lock_guard lock(mutex_);if(!size_)return;auto* sink=Sink();for(size_t offset=0;offset<size_;offset+=Chunk){const auto n=(std::min)(Chunk,size_-offset);if(sink->sputn(chunks_[offset/Chunk].get(),n)!=static_cast<std::streamsize>(n))throw std::runtime_error("diagnostic write failed");}if(sink->pubsync()!=0)throw std::runtime_error("diagnostic flush failed");size_=0;chunks_.clear();}
    size_t Total()const{return total_;}size_t Peak()const{return peak_;}size_t Rejected()const{return rejected_;}
};
class DiagnosticFile:public std::ostream {
    DiagnosticBuffer buffer_;
public:
    explicit DiagnosticFile(std::streambuf* fallback=nullptr):std::ostream(nullptr),buffer_(fallback){rdbuf(&buffer_);}
    void open(const std::filesystem::path& p,std::ios::openmode mode=std::ios::out){try{buffer_.Open(p,mode);}catch(...){setstate(std::ios::failbit);}}
    bool is_open()const{return buffer_.IsOpen()&&good();}
};
inline std::ostream& DiagnosticStdout(){static DiagnosticFile out(std::cout.rdbuf());return out;}
inline std::ostream& DiagnosticStderr(){static DiagnosticFile out(std::cerr.rdbuf());return out;}
class DiagnosticScope {
    bool active_=false;
public:
    void Start(){auto& r=DiagnosticRegistryInstance();std::lock_guard lock(r.mutex);if(r.deferred)throw std::runtime_error("nested diagnostic scope");for(auto* b:r.buffers)b->ResetMetrics();r.deferred=true;active_=true;}
    // Call only after every network/codec producer has stopped.
    void Finish(const std::filesystem::path& report){if(!active_)return;auto& r=DiagnosticRegistryInstance();std::lock_guard lock(r.mutex);size_t bytes=0,peak=0,rejected=0;for(auto* b:r.buffers){b->Drain();bytes+=b->Total();peak+=b->Peak();rejected+=b->Rejected();}r.deferred=false;active_=false;
        std::ofstream out(report);out.exceptions(std::ios::badbit|std::ios::failbit);out<<"{\"deferred\":true,\"bytes\":"<<bytes<<",\"sum_peak_bytes\":"<<peak<<",\"rejected_writes\":"<<rejected<<",\"per_sink_limit_bytes\":16777216,\"flushed_after_workers_stopped\":true}";out.close();if(rejected)throw std::runtime_error("diagnostic journal capacity exceeded; evidence incomplete");}
    ~DiagnosticScope(){if(active_){auto& r=DiagnosticRegistryInstance();std::lock_guard lock(r.mutex);for(auto* b:r.buffers)try{b->Drain();}catch(...){}r.deferred=false;}}
};
}

#include <cstring>
#include <cstdio>
#include <cinttypes>
#include <cstdint>
#include <memory>
#include <ebml/EbmlHead.h>
#include <ebml/EbmlVoid.h>
#include <ebml/EbmlCrc32.h>
#include <ebml/EbmlStream.h>
#include <ebml/IOCallback.h>
#include <matroska/KaxSegment.h>
#include <matroska/KaxSemantic.h>
#include <ebml/EbmlSubHead.h>
#include <matroska/KaxCluster.h>
#include <matroska/KaxBlock.h>
using namespace libebml;
using namespace libmatroska;
class Reader : public IOCallback {
public:
 const unsigned char* b; size_t n,pos=0; size_t limit;
 Reader(const unsigned char* data,size_t len):b(data),n(len),limit(len){}
 uint32_t read(void* buf,size_t size) override {
   if(size>limit-pos) size=limit-pos;
   memcpy(buf,b+pos,size); pos+=size; return size;
 }
 void setFilePointer(int64_t off,seek_mode mode) override {
   int64_t start=mode==seek_beginning?0:mode==seek_current?pos:n;
   if(off < -start || off > int64_t(limit)-start) throw 1;
   pos=start+off;
 }
 size_t write(const void*,size_t) override {throw 2;}
 uint64_t getFilePointer() override {return pos;}
 void close() override {}
};
struct Timeline {
 uint64_t scale=1000000, frame_ns=0, track=0, previous=0, end_ns=0;
 unsigned tracks=0, frames=0;
 bool scale_seen=false, kind=false, codec=false, webm=false;
};
// Whole-file transport uses one bounded static buffer. The wrapper supplies
// the same hash-bound stdin pipe and existing deadline; no file or fd transfer.
// Keep block allocations at the old input ceiling and element/depth bounds fixed.
constexpr size_t MAX_FILE_BYTES=25u*1024u*1024u;
constexpr size_t MAX_BLOCK_BYTES=2u*1024u*1024u;
constexpr uint64_t MAX_NS=28800000000000ULL;
static int walk(Reader&r,EbmlStream&s,EbmlElement& parent,size_t end,int depth,unsigned &elements,unsigned &blocks,Timeline &t,uint64_t cluster=UINT64_MAX) {
 if(depth>14) return 10;
 bool cluster_seen=false;
 while(r.pos<end){
  auto start=r.pos; int up=0;
  std::unique_ptr<EbmlElement> item(s.FindNextElement(EBML_CONTEXT(&parent),up,end-start,true,0));
  if(!item || item->GetElementPosition()!=start || r.pos<=start || r.pos>end || ++elements>10000) return 11;
  if(up>0&& !parent.IsFiniteSize()){r.pos=start;return 0;}
  if((up!=0 && !(up==-1 && (dynamic_cast<EbmlVoid*>(item.get()) || dynamic_cast<EbmlCrc32*>(item.get())))) || item->IsDummy())return 12;
  bool finite=item->IsFiniteSize();
  if(!finite && (!item->IsMaster() || dynamic_cast<KaxCluster*>(item.get())==nullptr))return 13;
  if(finite && item->GetSize()>end-r.pos)return 14;
  auto child_end=finite ? r.pos+item->GetSize():end;
  if(dynamic_cast<EbmlCrc32*>(item.get()) || dynamic_cast<KaxBlockGroup*>(item.get()) ||
     dynamic_cast<KaxTrackTimecodeScale*>(item.get()) || dynamic_cast<KaxTrackOffset*>(item.get()) ||
     dynamic_cast<KaxCodecDelay*>(item.get()) || dynamic_cast<KaxContentEncodings*>(item.get())) return 21;
  if(dynamic_cast<KaxTrackEntry*>(item.get()) && ++t.tracks!=1)return 21;
  if(dynamic_cast<KaxCluster*>(&parent) && !dynamic_cast<KaxClusterTimecode*>(item.get()) && !dynamic_cast<KaxSimpleBlock*>(item.get()) && !dynamic_cast<EbmlVoid*>(item.get())) return 21;
  if(item->IsMaster()){
   auto old=r.limit;r.limit=child_end;
   auto code=walk(r,s,*item,child_end,depth+1,elements,blocks,t,cluster);
   r.limit=old;
   if(code)return code;
  }else if(dynamic_cast<KaxInternalBlock*>(item.get())){
   if(item->GetSize()>MAX_BLOCK_BYTES)return 26;
   auto old=r.limit;r.limit=child_end;
   auto loaded=item->ReadData(r,SCOPE_ALL_DATA);
   r.limit=old;
   if(loaded!=item->GetSize()||r.pos!=child_end)return 15;
   auto *b=static_cast<KaxInternalBlock*>(item.get());
   if(!dynamic_cast<KaxSimpleBlock*>(item.get())||b->NumberFrames()!=1||t.tracks!=1||
      !t.webm||!t.kind||!t.codec||!t.track||b->TrackNum()!=t.track||!t.frame_ns||
      !cluster_seen||!t.scale||t.scale>MAX_NS||t.frame_ns>MAX_NS)return 22;
   const int32_t relative=b->GetRelativeTimestamp();
   if(relative<0||cluster>MAX_NS/t.scale||uint64_t(relative)>MAX_NS/t.scale-cluster)return 23;
   uint64_t start_ns=(cluster+uint64_t(relative))*t.scale;
   if(t.frames ? (start_ns<=t.previous || start_ns-t.previous!=t.frame_ns) : start_ns!=0)return 24;
   if(start_ns>MAX_NS-t.frame_ns)return 23;
   t.previous=start_ns;t.end_ns=start_ns+t.frame_ns;++t.frames;
   ++blocks;
  }else if(dynamic_cast<EDocType*>(item.get())||dynamic_cast<KaxCodecID*>(item.get())){
   if(item->GetSize()>12||item->ReadData(r,SCOPE_ALL_DATA)!=item->GetSize())return 25;
   auto *field=static_cast<EbmlString*>(item.get());
   if(dynamic_cast<EDocType*>(item.get())){
      if(t.webm||field->GetValue()!="webm")return 25;
      t.webm=true;
   }else{if(t.codec||t.frames||field->GetValue()!="V_VP9")return 25;t.codec=true;}
  }else if(dynamic_cast<KaxTimecodeScale*>(item.get())||dynamic_cast<KaxClusterTimecode*>(item.get())||
           dynamic_cast<KaxTrackNumber*>(item.get())||dynamic_cast<KaxTrackType*>(item.get())||
           dynamic_cast<KaxTrackDefaultDuration*>(item.get())){
   if(item->GetSize()>8||!item->GetSize()||item->ReadData(r,SCOPE_ALL_DATA)!=item->GetSize())return 26;
   uint64_t v=static_cast<EbmlUInteger*>(item.get())->GetValue();
   if(dynamic_cast<KaxTimecodeScale*>(item.get())){if(t.scale_seen||t.frames||!v||v>MAX_NS)return 26;t.scale_seen=true;t.scale=v;}
   else if(dynamic_cast<KaxClusterTimecode*>(item.get())){if(cluster_seen||!dynamic_cast<KaxCluster*>(&parent))return 26;cluster_seen=true;cluster=v;}
   else if(dynamic_cast<KaxTrackNumber*>(item.get())){if(t.track||!v||v>255||t.frames)return 26;t.track=v;}
   else if(dynamic_cast<KaxTrackType*>(item.get())){if(t.kind||v!=1||t.frames)return 26;t.kind=true;}
   else {if(t.frame_ns||!v||v>MAX_NS||t.frames)return 26;t.frame_ns=v;}
  }else r.pos=child_end;
  if(finite&&r.pos!=child_end)return 16;
 }
 return 0;
}
extern "C" int proof(const unsigned char* data,size_t len,uint64_t* end,unsigned* frames) {
 if(!len||len>MAX_FILE_BYTES)return 1;
 try{
 Reader r(data,len);EbmlStream s(r);
 std::unique_ptr<EbmlElement> header(s.FindNextID(EBML_INFO(EbmlHead),len));
 if(!header||header->GetElementPosition()!=0||!header->IsFiniteSize()||header->GetSize()>len-r.pos)return 2;
 unsigned elements=0,blocks=0; Timeline t;
 auto header_end=r.pos+header->GetSize();r.limit=header_end;
 auto header_rc=walk(r,s,*header,header_end,0,elements,blocks,t);
 r.limit=len;
 if(header_rc||!t.webm)return header_rc?header_rc:25;
 auto start=r.pos;
 std::unique_ptr<EbmlElement> segment(s.FindNextID(EBML_INFO(KaxSegment),len-r.pos));
 if(!segment||segment->GetElementPosition()!=start||(segment->IsFiniteSize()&&segment->GetSize()!=len-r.pos))return 3;
 auto rc=walk(r,s,*segment,len,0,elements,blocks,t);
 if(rc)return rc;
 if(r.pos!=len||blocks<2||!t.end_ns||!end||!frames)return 4;
 *end=t.end_ns; *frames=t.frames;
 return 0;
 }catch(...){return 20;}
}


// The worker passes only the already hash-bound upload on stdin.
int main(int argc, char**) {
 if (argc!=1) return 30;
 static unsigned char buf[MAX_FILE_BYTES+1];
 const size_t len=std::fread(buf,1,sizeof(buf),stdin);
 if (std::ferror(stdin)) return 31;
 if (len>MAX_FILE_BYTES) return 1;
 if (!std::feof(stdin)) return 31;
 uint64_t end=0;
 unsigned frames=0;
 const int code=proof(buf,len,&end,&frames);
 if (code==0 && std::printf("code=0 ns=%" PRIu64 " frames=%u\n",end,frames)<0) return 32;
 return code;
}

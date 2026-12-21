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
#include <ebml/EbmlSInteger.h>
#include <ebml/EbmlFloat.h>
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


// Independent two-track saved profile; kept separate from the existing VP9 proof.
namespace saved_pair {
constexpr size_t MAX_FILE_BYTES=25u*1024u*1024u;
constexpr size_t MAX_BLOCK_BYTES=2u*1024u*1024u;
constexpr uint64_t TICK=1000000,MAX_NS=28800000000000ULL,FRAME=100*TICK;
struct Track {
 uint64_t number=0,kind=0,frame=0,delay=0,seek=0,w=0,h=0;
 bool codec=false,head=false;
};
struct BlockTail { uint64_t ts=0, dur=0; int64_t pad=0; bool block=false, duration=false, padding=false; };
struct Timeline {
 Track v[2]; unsigned tracks=0, frames=0, packets=0, nodes=0, clusters=0;
 uint64_t videoEnd=0,audioEnd=0,declared=0;
 bool webm=false,scale=false,completed=false,saved=false; unsigned emittedGroup=0;
};
static int scan(Reader&r,EbmlStream&s,EbmlElement&parent,size_t end,int depth,Timeline&t,
                Track* track=nullptr,uint64_t cluster=UINT64_MAX,BlockTail* group=nullptr) {
 if(depth>14)return 10;
 bool cluster_seen=false;
 bool segment=dynamic_cast<KaxSegment*>(&parent)!=nullptr;
 while(r.pos<end) {
  auto start=r.pos;int up=0;
  std::unique_ptr<EbmlElement> e(s.FindNextElement(EBML_CONTEXT(&parent),up,end-start,true,0));
  if(!e||e->GetElementPosition()!=start||r.pos<=start||r.pos>end||++t.nodes>10000)return 11;
  if((up!=0 && !(up==-1 && dynamic_cast<EbmlVoid*>(e.get())))||e->IsDummy())return 12;
  if(!e->IsFiniteSize())return 13;
  auto sz=e->GetSize();
  if(sz>end-r.pos)return 14;
  auto child_end=r.pos+sz;
  if(t.saved && t.completed && segment)return 28;
  if(dynamic_cast<EbmlCrc32*>(e.get())||dynamic_cast<KaxTrackTimecodeScale*>(e.get())||
     dynamic_cast<KaxTrackOffset*>(e.get())||dynamic_cast<KaxContentEncodings*>(e.get())) return 21;
  if(group && !dynamic_cast<KaxBlock*>(e.get()) && !dynamic_cast<KaxBlockDuration*>(e.get()) &&
     !dynamic_cast<KaxDiscardPadding*>(e.get()))return 22;
  if(dynamic_cast<KaxCluster*>(&parent)&& !dynamic_cast<KaxClusterTimecode*>(e.get())&&
     !dynamic_cast<KaxSimpleBlock*>(e.get())&&!dynamic_cast<KaxBlockGroup*>(e.get())&&
     !dynamic_cast<EbmlVoid*>(e.get()))return 22;
  if(dynamic_cast<KaxBlockGroup*>(e.get())) {
   if(!cluster_seen||t.completed||group)return 22;
   BlockTail local;
   auto old=r.limit;r.limit=child_end;
   int rc=scan(r,s,*e,child_end,depth+1,t,track,cluster,&local);
   r.limit=old;
   if(rc)return rc;
   if(!local.block||!local.duration||!local.padding||local.pad<=0||uint64_t(local.pad)>=20*TICK||
      (uint64_t(local.pad)*48000)%1000000000ULL)return 27;
   uint64_t ticks=(2*(20*TICK-uint64_t(local.pad))+TICK)/(2*TICK);
   if(!ticks||ticks!=local.dur||local.ts>MAX_NS-ticks*TICK)return 27;
   t.audioEnd=local.ts+ticks*TICK;t.completed=true;++t.emittedGroup;
  } else if(e->IsMaster()) {
   Track* next=track;
   if(dynamic_cast<KaxTrackEntry*>(e.get())) {
    if(track||t.tracks==2||t.frames||t.packets)return 21;
    next=&t.v[t.tracks++];
   }
   if(dynamic_cast<KaxCluster*>(e.get())) {
    if(!segment||t.completed||t.tracks!=2)return 22;
    const auto &v=t.v[0], &a=t.v[1];
    if(v.number!=1||v.kind!=1||!v.codec||v.frame!=FRAME||!v.w||!v.h||v.w>16383||v.h>16383||v.w*v.h>3840u*2160u||
       a.number!=2||a.kind!=2||!a.codec||!a.head||a.delay!=6500000||a.seek!=80*TICK||
       (a.frame&&a.frame!=20*TICK)||!t.scale)return 25;
    ++t.clusters;
   }
   auto old=r.limit;r.limit=child_end;
   int rc=scan(r,s,*e,child_end,depth+1,t,next,cluster,group);
   r.limit=old;
   if(rc)return rc;
  } else if(dynamic_cast<KaxInternalBlock*>(e.get())) {
   if(t.completed||sz<5||sz>MAX_BLOCK_BYTES||
      (r.b[r.pos]!=0x81&&r.b[r.pos]!=0x82)||(r.b[r.pos+3]&6))return 22;
   auto old=r.limit;r.limit=child_end;
   auto loaded=e->ReadData(r,SCOPE_ALL_DATA);
   r.limit=old;
   if(loaded!=sz||r.pos!=child_end)return 15;
   auto &blk=static_cast<KaxInternalBlock&>(*e);
   if(blk.NumberFrames()!=1||!t.scale||!t.webm||cluster==UINT64_MAX)return 22;
   const int32_t rel=blk.GetRelativeTimestamp();
   if(rel<0||cluster>MAX_NS/TICK||uint64_t(rel)>MAX_NS/TICK-cluster)return 23;
   uint64_t ts=(cluster+uint64_t(rel))*TICK;
   const auto &pkt=blk.GetBuffer(0);
   const uint8_t* payload=pkt.Buffer();auto n=pkt.Size();
   if(blk.TrackNum()==1) {
    if(group||!dynamic_cast<KaxSimpleBlock*>(e.get())||!cluster_seen||n<3||!(payload[0]&16)||
       ts!=uint64_t(t.frames)*FRAME||ts>MAX_NS-FRAME)return 24;
    if(!t.frames && (payload[0]&1))return 25;
    if(!(payload[0]&1) && (n<10||payload[3]!=0x9d||payload[4]!=0x01||payload[5]!=0x2a||
       (((uint32_t(payload[7])<<8)|payload[6])&0x3fff)!=t.v[0].w||
       (((uint32_t(payload[9])<<8)|payload[8])&0x3fff)!=t.v[0].h))return 25;
    t.videoEnd=ts+FRAME;++t.frames;
   } else if(blk.TrackNum()==2) {
    if(n<=1||n>1275||(payload[0]&3)!=0||
       (group?!dynamic_cast<KaxBlock*>(e.get()):!dynamic_cast<KaxSimpleBlock*>(e.get())||!cluster_seen))return 22;
    unsigned cfg=payload[0]>>3;
    unsigned samples=cfg>=16 ? (120u<<(cfg&3u)) : cfg>=12 ? (480u<<(cfg&1u)) :
                     ((cfg&3u)==3u ? 2880u : (480u<<(cfg&3u)));
    uint64_t nominal=uint64_t(t.packets)*20*TICK;
    if(samples!=960|| (ts>nominal ? ts-nominal : nominal-ts)>TICK)return 24;
    if(group) { if(group->block)return 22;group->block=true;group->ts=ts; }
    ++t.packets;
   } else return 22;
  } else if(dynamic_cast<EDocType*>(e.get())||dynamic_cast<KaxCodecID*>(e.get())) {
   if(!sz||sz>12||e->ReadData(r,SCOPE_ALL_DATA)!=sz)return 25;
   const auto value=static_cast<EbmlString&>(*e).GetValue();
   if(dynamic_cast<EDocType*>(e.get())) { if(t.webm||value!="webm")return 25;t.webm=true; }
   else { if(!track||track->codec||value!=(track==&t.v[0]?"V_VP8":"A_OPUS"))return 25;track->codec=true; }
  } else if(dynamic_cast<KaxCodecPrivate*>(e.get())) {
   constexpr char opHead[]="OpusHead\x01\x01\x38\x01\x80\xbb\0\0\0\0\0";
   if(track!=&t.v[1]||track->head||sz!=19||std::memcmp(r.b+r.pos,opHead,19))return 25;
   track->head=true;r.pos=child_end;
  } else if(dynamic_cast<KaxDuration*>(e.get())) {
   if(t.declared||t.saved||sz!=8||e->ReadData(r,SCOPE_ALL_DATA)!=sz)return 26;
   const double val=static_cast<EbmlFloat&>(*e).GetValue();
   if(!(val>0&&val<=double(MAX_NS/TICK)))return 26;
   auto v=uint64_t(val);if(double(v)!=val)return 26;t.declared=v*TICK;
  } else if(dynamic_cast<KaxDiscardPadding*>(e.get())) {
   if(!group||group->padding||!sz||sz>8||e->ReadData(r,SCOPE_ALL_DATA)!=sz)return 27;
   group->pad=static_cast<EbmlSInteger&>(*e).GetValue();group->padding=true;
  } else if(dynamic_cast<KaxTimecodeScale*>(e.get())||dynamic_cast<KaxClusterTimecode*>(e.get())||
            dynamic_cast<KaxTrackNumber*>(e.get())||dynamic_cast<KaxTrackType*>(e.get())||
            dynamic_cast<KaxTrackDefaultDuration*>(e.get())||dynamic_cast<KaxCodecDelay*>(e.get())||
            dynamic_cast<KaxSeekPreRoll*>(e.get())||dynamic_cast<KaxVideoPixelWidth*>(e.get())||
            dynamic_cast<KaxVideoPixelHeight*>(e.get())||dynamic_cast<KaxBlockDuration*>(e.get())) {
   if(!sz||sz>8||e->ReadData(r,SCOPE_ALL_DATA)!=sz)return 26;
   uint64_t v=static_cast<EbmlUInteger&>(*e).GetValue();
   if(dynamic_cast<KaxTimecodeScale*>(e.get())){if(t.scale||t.clusters||v!=TICK)return 26;t.scale=true;}
   else if(dynamic_cast<KaxClusterTimecode*>(e.get())){if(cluster_seen||!dynamic_cast<KaxCluster*>(&parent))return 26;cluster_seen=true;cluster=v;}
   else if(dynamic_cast<KaxBlockDuration*>(e.get())){if(!group||group->duration||!v)return 27;group->duration=true;group->dur=v;}
   else {
    if(!track||!v)return 26;
    uint64_t* dest=dynamic_cast<KaxTrackNumber*>(e.get())?&track->number:
     dynamic_cast<KaxTrackType*>(e.get())?&track->kind:
     dynamic_cast<KaxTrackDefaultDuration*>(e.get())?&track->frame:
     dynamic_cast<KaxCodecDelay*>(e.get())?&track->delay:
     dynamic_cast<KaxSeekPreRoll*>(e.get())?&track->seek:
     dynamic_cast<KaxVideoPixelWidth*>(e.get())?&track->w:&track->h;
    if(*dest)return 26;
    *dest=v;
   }
  } else r.pos=child_end;
  if(r.pos!=child_end)return 16;
 }
 return 0;
}

static int proof(const unsigned char *data,size_t len,uint64_t* endpoint,unsigned* video,unsigned* audio,
                 unsigned* width,unsigned* height) {
 if(!endpoint||!video||!audio||!width||!height||!len||len>MAX_FILE_BYTES)return 1;
 try {
  Reader r(data,len);EbmlStream s(r);Timeline t;
  std::unique_ptr<EbmlElement> header(s.FindNextID(EBML_INFO(EbmlHead),len));
  if(!header||header->GetElementPosition()!=0||!header->IsFiniteSize()||header->GetSize()>len-r.pos)return 2;
  const auto header_end=r.pos+header->GetSize();
  r.limit=header_end;int rc=scan(r,s,*header,header_end,0,t);r.limit=len;
  if(rc||!t.webm)return rc?rc:25;
  const auto at=r.pos;
  std::unique_ptr<EbmlElement> seg(s.FindNextID(EBML_INFO(KaxSegment),len-r.pos));
  if(!seg||seg->GetElementPosition()!=at||(seg->IsFiniteSize()&&seg->GetSize()!=len-r.pos))return 3;
  t.saved=!seg->IsFiniteSize();
  if(!t.saved)return 21; // This new entry point qualifies only complete saved unknown-size Segments.
  rc=scan(r,s,*seg,len,0,t);
  if(rc)return rc;
  if(r.pos!=len||!t.clusters||t.frames<2||t.packets<2||t.emittedGroup!=1||!t.completed)return 28;
  uint64_t actual=t.videoEnd>t.audioEnd?t.videoEnd:t.audioEnd;
  if(!actual||actual>MAX_NS||(t.declared&&(t.declared>actual?t.declared-actual:actual-t.declared)>TICK))return 29;
  *endpoint=actual;*video=t.frames;*audio=t.packets;
  *width=unsigned(t.v[0].w);*height=unsigned(t.v[0].h);
  return 0;
 }catch(...){return 20;}
}
}

// The worker passes only the already hash-bound upload on stdin.
int main(int argc, char** argv) {
 const bool two_track=argc==2 && std::strcmp(argv[1],"--saved-vp8-opus")==0;
 if (argc!=1 && !two_track) return 30;
 static unsigned char buf[MAX_FILE_BYTES+1];
 const size_t len=std::fread(buf,1,sizeof(buf),stdin);
 if (std::ferror(stdin)) return 31;
 if (len>MAX_FILE_BYTES) return 1;
 if (!std::feof(stdin)) return 31;
 uint64_t end=0;
 unsigned frames=0;
 if(two_track){
  unsigned audio=0,w=0,h=0;
  const int code=saved_pair::proof(buf,len,&end,&frames,&audio,&w,&h);
  if(code)return code;
  return std::printf("code=0 ns=%" PRIu64 " frames=%u audio=%u w=%u h=%u\n",end,frames,audio,w,h)<0?32:0;
 }
 const int code=proof(buf,len,&end,&frames);
 if (code==0 && std::printf("code=0 ns=%" PRIu64 " frames=%u\n",end,frames)<0) return 32;
 return code;
}

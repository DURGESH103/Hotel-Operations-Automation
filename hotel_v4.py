"""Hotel day operator. Python 3.10+. Run python hotel_v4.py --test for offline checks."""
import getpass, json, os, queue, re, sys, threading, time, traceback
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlencode

BASE = "https://ai-interview.azzurrohotels.com/api/hotel/v1/"
SIZE = {"single": 1, "double": 2, "family": 3}
HELP = """During a day type a command and press Enter:
show                 rooms, waiting bookings and active notice
block 301 302        exclude rooms from new allocations
floor 3              exclude a floor
open 301 302         release excluded rooms
move 301             relocate occupant to best suitable free room
move 301 402         relocate to a specific suitable room
assign B12 402       assign a specific waiting booking
repair 301           queue urgent repair
clean 301            prioritize dirty vacant room
offline 301 302      exclude rooms from allocation AND cleaning
hold 301             suspend automatic cleaning here
resume 301           allow cleaning again
pause / go           pause / resume automatic actions (events continue)
ack                  clear reminder locally ONLY after resolving notice
help                 list commands"""
def norm(s):
    return str(s or "").lower().replace("’","'").replace("-", " ")

def preference(b):
    s = norm(b.get("comment"))
    size = SIZE.get(norm(b.get("room_type")), 1)
    if re.search(r"family room|need.*family|extra beds?|two children|2 children",s):
        size = 3
    elif re.search(r"double room|two beds|twin beds|separate beds|two adults",s):
        size = max(2,size)
    floors = {1,2,3,4}
    for i,word in enumerate(["first|ground|lowest","second","third","fourth|top|highest"],1):
        match = re.search(fr"(?:floor (?:{i}|{['one','two','three','four'][i-1]})\b|(?:{word}|{i}(?:st|nd|rd|th)) (?:floor|level))",s)
        if match:
            if re.search(r"avoid|not on|no |away from",s[:match.start()]):
                floors.discard(i)
            else:
                floors &= {i}
    if re.search(r"scared of heights|fear of heights|nothing above (?:the )?(?:second|2nd)|no higher than (?:the )?second",s):
        floors={1,2}
    if re.search(r"high floor|upper floor|higher floor",s):
        floors &= {3,4}
    if re.search(r"low floor|lower floor",s):
        floors &= {1,2}
    if str(b.get("step_free")).lower() in ("true","1","yes") or re.search(r"step free|wheelchair|no stairs|avoid stairs|stairs (?:are )?(?:a problem|difficult)|struggle.*stairs|cannot manage steps|without stairs|no steps|walking frame|can't .*stairs|cannot .*stairs|mobility|accessible|pram|unable to climb",s):
        floors = {1}
    return size, floors

def options(b,rooms,blocked):
    size,floors = preference(b)
    s = norm(b.get("comment"))
    def score(n):
        r = rooms[n]
        f = int(r["floor"])
        return (f not in floors, f == 1 and floors != {1},
                SIZE[r["type"]] - size, -f if 'quiet' in s else f,n)
    specific=re.search(r"(?:room |#)([1-4]0[1-5])",s)
    def rank(n):
        return (bool(specific and specific[1]!=n),score(n))
    return sorted([n for n,r in rooms.items() if n not in blocked
                   and not r.get("occupied_by") and r["clean"] and not r.get("cleaner_inside")
                   and SIZE[r["type"]] >= size and (int(r["floor"]) in floors or (len(floors)>1 and not re.search(r"scared of heights|nothing above|fear of heights|no higher than",s)))
                   and not re.search(fr"(?:avoid|not|except) (?:room )?{n}\b",s)],key=rank)

def plan(wait,rooms,blocked):
    # Augment a matching so a flexible guest can yield a scarce room.
    choices = {k:options(b,rooms,blocked) for k,b in wait.items()}
    used = {}
    def place(k,seen):
        for n in choices[k]:
            if n not in used:
                used[n]=k
                return True
        for n in choices[k]:
            if n not in seen:
                seen.add(n)
                if place(used[n],seen):
                    used[n]=k
                    return True
        return False
    for k in sorted(wait,key=lambda x:(len(choices[x]),not wait[x].get("comment"))):
        place(k,set())
    return list(used.items())

def answer(text):
    s=norm(text)
    rules = {
      "safety":r"danger|unsafe|hazard|sparks?|sparking|electric shock|exposed wire|smoke|burning|fire\b|gas (smell|leak)|gas in|socket.*hot|live wire|electric.*buzz|someone.*trying.*door|smell.*gas|injur|hurt|blood|bleeding|slip|trip hazard|broken glass|shattered|sharp|flood|water.*(?:light|socket|electric|ceiling)|ceiling.*(?:water|fall)|threat|fight|trapped|intruder|emergency|unconscious|can't breathe|cannot breathe|scald|door.*won't lock|door.*doesn't lock",
      "refund":r"refund|money back|reimburs|compensat|discount|charge back|return.*money|credit my|partial credit",
      "noise":r"nois|loud|party|music|shout|banging|can't sleep|cannot sleep|keep.*awake",
      "late_arrival":r"late (?:arrival|check in)|arriving after|late to check|(?:arriv|check.?in|running|getting in|be |coming|reach).{0,24}late|delay|after midnight|late tonight",
      "early_checkin":r"before (?:the )?(?:usual |normal )?check ?in|early.{0,20}(?:check|arriv|room)|(?:check.?in|arriv|come|get in).{0,25}(?:early|earlier|before)",
      "lost_property":r"lost|left (?:my|a |an |something|behind|the |some |our )|forgot|missing|can't find|cannot find|found my",
      "room_problem":r"no funciona|poca agua|sin agua caliente|no sale agua|burning smell.*(?:socket|outlet|plug)|broken|not work|doesn't work|isn't work|won't (?:open|close|start|flush|lock|turn|switch|work|drain)|stopped working|isn't working|leak|drip|clog|blocke|no hot|no cold|no water|no power|no heat|not (?:drain|flush|cool|heat|turn|lock)|doesn't (?:drain|flush|cool|heat|turn|lock)|repair|fault|fix\b|stuck|jammed|overflow|flood|cracked|damaged|sparking|sparks|exposed wire|water.*ceiling|ceiling.*water|air con.*(?:warm|hot|off)|aircon.*(?:warm|hot|off)|heater.*cold|too (hot|cold)|can't (?:open|close|lock)|out of order|is dead|keeps turning off|light.*(?:out|flicker)|dirty|bad smell",
      "question":r"\b(?:what time|when does|where is|how (?:do|can|much)|is there|do you have|can you tell)\b|breakfast (?:finish|start|time|served|included)|parking|wifi|wi fi|check.?out time"
    }
    topics=[k for k,p in rules.items() if re.search(p,s)] or ["question"]
    lines={
      "safety":"Please move away from the hazard if safe and call local emergency services for immediate danger. I am escalating this urgently.",
      "refund":"Only the manager can decide compensation. I am referring your request for review.",
      "noise":"We will follow up on the disturbance. Please let us know if it continues.",
      "late_arrival":"Thanks for letting us know. I will check late access arrangements with reception and confirm how to enter.",
      "early_checkin":"Early check-in depends on availability and cleaning. Please share your arrival time so we can check.",
      "lost_property":"Please confirm the item description and last location so housekeeping can check.",
      "room_problem":"I am flagging the room issue for staff to check. Please let us know if access is restricted.",
      "question":"I will check the details with reception and follow up with you."
    }
    if re.search(r"no funciona|poca agua|sin agua caliente|no sale agua",s):
        lines["room_problem"]="Lamento el problema. Voy a solicitar una revisión de mantenimiento."
    return dict(text=" ".join(lines[t] for t in topics),
                topics=topics,escalate=bool({"safety","refund"} & set(topics)))

def minutes(value):
    m=re.search(r"(\d{1,2}):(\d{2})",str(value))
    return int(m[1])*60+int(m[2]) if m else 0

class API:
    def __init__(self,key):
        self.key=key
        self.next=0
        self.clock="?"
    def __call__(self,path,**body):
        time.sleep(max(0,self.next-time.monotonic()))
        self.next=time.monotonic()+0.26
        req=Request(BASE+path,json.dumps(body).encode() if body else None,
                    {"Authorization":"Bearer "+self.key,"Content-Type":"application/json"})
        try:
            with urlopen(req,timeout=5) as response:
                d=json.load(response)
        except HTTPError as e:
            reason=e.read().decode(errors="replace")[:300].replace(self.key,"***")
            if path=="reply" and e.code==409 and "already has a reply" in reason:
                print("Reply confirmed",body["message_id"])
                return {"confirmed":True}
            print(self.clock,path,e.code,reason)
            if e.code==410 and "day is over" in reason.lower():
                raise SystemExit("Hotel day finished. Check your score.")
            if e.code in (401,403): raise SystemExit("Check your key and active day.")
            if e.code>=500 or e.code==429: raise
            if not body: raise
            return None
        self.clock=d.get("hotel_time",self.clock)
        if d.get("error") or d.get("success") is False or d.get("ok") is False:
            print(path,d)
            if not body: raise ValueError("API read failed")
            return None
        if body: print(self.clock,path,body.get("room",body.get("message_id")),"OK")
        return d

class Day:
    def __init__(self,api):
        self.api=api
        self.books,self.rooms,self.wait,self.mail,self.dirty={},{},{},{},{}
        self.block,self.hold,self.done,self.seen=set(),set(),set(),set()
        self.repairs,self.cleaning={},set()
        self.cursor=0
        self.busy=self.alert=""
        self.paused=False
        self.remind=0
        self.last_wait=None
        self.arrivals={}
        self.report_at=-100
        self.shapes=set()
        self.need_report=False
        self.priority=None
        self.pending_repairs={}
        self.inspection=set()
        self.release=0
        self.inspection_state=None
        self.page_mode=None
        self.printed_report=False

    def booking_rows(self):
        page=self.api("bookings")
        rows=list(page["bookings"])
        ids={str(x["booking_id"]) for x in rows}
        if not self.printed_report:
            print("Booking response fields:",list(page))
            self.printed_report=True
        # Only follow local booking paths. Never forward credentials to a link.
        for i in range(2,11):
            meta={**page,**(page.get("pagination") or {})} if isinstance(page.get("pagination"),dict) else page
            if meta.get("has_more") is False: break
            if str(meta.get("total","")).isdigit() and len(ids)>=int(meta["total"]): break
            params=None
            for key,arg in (("next_cursor","cursor"),("next_page","page"),("next_offset","offset"),("next_after","after"),("next","after")):
                token=meta.get(key)
                if token is None or token is False or token=="": continue
                if isinstance(token,str) and "?" in token:
                    from urllib.parse import parse_qsl
                    params=dict(parse_qsl(token.split("?",1)[1]))
                elif isinstance(token,(str,int)):
                    params={arg:token}
                if params: break
            if not params:
                if any(key in meta for key in ("next_page","next_cursor","next","next_offset","next_after")): break
                if self.page_mode=="single" or len(page["bookings"])!=8: break
                params={"page":i} if self.page_mode!="offset" else {"offset":len(ids)}
            try:
                more=self.api("bookings?"+urlencode(params))
                fresh=[b for b in more["bookings"] if str(b["booking_id"]) not in ids]
                if not fresh and i==2 and params=={"page":2} and self.page_mode is None:
                    more=self.api("bookings?offset=8")
                    fresh=[b for b in more["bookings"] if str(b["booking_id"]) not in ids]
                    self.page_mode="offset" if fresh else "single"
                if not fresh: break
                if params=={"page":2} and self.page_mode is None: self.page_mode="page"
                rows.extend(fresh)
                ids.update(str(b["booking_id"]) for b in fresh)
                page=more
            except (OSError,KeyError,ValueError) as err:
                print("Partial report:",err)
                self.need_report=True
                if isinstance(err,HTTPError) and err.code==400: self.page_mode="single"
                break
        return rows

    def check_inspection(self):
        if not self.inspection: return
        if minutes(self.api.clock)>=self.release:
            self.block.difference_update(self.inspection)
            self.inspection.clear()
            self.alert=""
            print("Inspection window ended. Rooms released.")
            return
        self.block.update(self.inspection)
        for n in sorted(self.inspection):
            r=self.rooms[n]
            if not r.get("occupied_by"): continue
            k=str(r["occupied_by"])
            b=self.books.setdefault(k,{"booking_id":r["occupied_by"]})
            # Keep at least the current capacity when original details are absent.
            b.setdefault("room_type",r["type"])
            if int(r["floor"])==1 and b.get("step_free") is None: b["step_free"]=True
            choices=options(b,self.rooms,self.block)
            if choices:
                print("Inspection relocation",n,"to",choices[0])
                self.assign(k,choices[0])
                self.refresh()
        state={n:("occupied" if self.rooms[n].get("occupied_by") else
                  "cleaning" if self.rooms[n].get("cleaner_inside") else
                  "ready" if self.rooms[n]["clean"] else "dirty") for n in self.inspection}
        if state!=self.inspection_state:
            print(self.api.clock,"Inspection check",state)
            self.inspection_state=state

    def report(self):
        self.need_report=False
        rows=self.booking_rows()
        self.report_at=minutes(self.api.clock)
        print(self.api.clock,"Booking report:",len(rows),"rows. Waiting IDs absent:",
              sorted(set(self.wait)-{str(r["booking_id"]) for r in rows}))
        for b in rows:
            k=str(b["booking_id"])
            if norm(b.get("status")) in ("cancelled","checked_out","left","no_show","walked"):
                self.wait.pop(k,None)
                self.done.add(k)
                continue
            rec=self.books.setdefault(k,{})
            for field,value in b.items():
                if field not in rec or rec[field] is None: rec[field]=value
            if norm(rec.get("status")) in ("waiting","arrived","waiting_for_room") and k not in self.done:
                self.wait[k]=rec
                self.arrivals.setdefault(k,self.report_at)
    def events(self):
        for _ in range(8):
            page=self.api("events?"+urlencode({"after":self.cursor}))
            for e in page["events"]:
                if e["event_id"] in self.seen: continue
                self.handle(e["type"],e["data"],e.get("occurred_at"))
                self.seen.add(e["event_id"])
            after=page.get("next",self.cursor)
            if after is None or after==self.cursor: break
            self.cursor=after
            if len(page["events"])<50: break
    def handle(self,t,d,when=None):
        if t in ("booking.created","booking.changed","guest.arrived"):
            shape=(t,tuple(sorted(d)))
            if shape not in self.shapes:
                print("Event fields",shape)
                self.shapes.add(shape)
            for name in ("details","booking_details","reservation","new_booking","fields"):
                if isinstance(d.get(name),dict): d={**d,**d[name]}
        if isinstance(d.get("booking"),dict):
            d={**d,**d["booking"]}
        k=str(d.get("booking_id"))
        if t.startswith("booking.") or t.startswith("guest."):
            b=self.books.setdefault(k,{"booking_id":d["booking_id"]})
            if t in ("booking.created","booking.changed"):
                for field in ("room_type","step_free","children","comment","guest","arrival_time"):
                    if field in d: b[field]=d[field]
                changes=d.get("changes",d.get("changed",d))
                if isinstance(changes,dict):
                    for field,v in changes.items():
                        b[field]=v.get("new",v) if isinstance(v,dict) else v
                if isinstance(changes,list):
                    for change in changes:
                        if isinstance(change,dict) and "field" in change: b[change["field"]]=change.get("new",change.get("value"))
                if "field" in d: b[d["field"]]=d.get("new_value",d.get("value"))
                for field,v in list(b.items()):
                    if isinstance(v,dict) and ("new" in v or "to" in v):
                        b[field]=v.get("new",v.get("to"))
                if t=="booking.created" and not b.get("room_type"): self.need_report=True
            elif t=="guest.arrived" and k not in self.done:
                for field in ("room_type","step_free","children","comment","guest"):
                    if d.get(field) is not None: b[field]=d[field]
                self.arrivals[k]=minutes(when or self.api.clock)
                self.wait[k]=b
                if not b.get("room_type"):
                    print("Missing room type",k,"arrival fields",list(d))
                    self.need_report=True
                print(self.api.clock,"arrival",k,b.get("comment"))
            elif t in ("booking.cancelled","guest.checked_out"):
                self.wait.pop(k,None)
                self.done.add(k)
                if t=="guest.checked_out": self.dirty.setdefault(str(d["room"]),None)
        elif t=="message.received":
            self.mail[d["message_id"]]=d
        elif t=="repair.finished":
            n=str(d["room"])
            if self.busy==n: self.busy=""
        elif t=="cleaning.finished":
            n=str(d["room"])
            self.cleaning.discard(n)
            self.dirty.pop(n,None)
        elif t=="notice":
            self.alert=d["text"]
            match=re.search(r"rooms?\s+([1-4]0[1-5]) and ([1-4]0[1-5]) must be empty and clean at (\d{1,2}:\d\d) and stay that way for (one|1) hour\b",self.alert,re.I)
            if match:
                self.inspection=set(match.group(1,2))
                self.release=minutes(match[3])+60
                self.block.update(self.inspection)
                print("AUTO INSPECTION",self.inspection,"until %02d:%02d"%divmod(self.release,60))
            else:
                print("MANUAL NOTICE - read the deadline and use commands")
            print("\a\n!!! NOTICE !!!",self.alert,"\n",HELP)
            self.remind=time.monotonic()+12
            print("Automation continues. Type pause if the notice requires it.")
        else: print("Unknown event",t,d)
    def refresh(self):
        self.rooms={str(r["room"]):r for r in self.api("rooms")["rooms"]}
        for r in self.rooms.values():
            r["type"]=norm(r["type"])
        self.cleaning={n for n,r in self.rooms.items() if r.get("cleaner_inside")}
        for n,r in self.rooms.items():
            if r.get("occupied_by"):
                who=r["occupied_by"]
                k=str(who)
                if k not in self.books:
                    k=next((key for key,b in self.books.items() if b.get("guest")==who and key not in self.done),k)
                if k in self.books:
                    self.books[k]["room"]=r["room"]
                    self.wait.pop(k,None)
            if r["clean"] or r.get("occupied_by"): self.dirty.pop(n,None)
            else: self.dirty.setdefault(n,None)
    def assign(self,k,n):
        b=self.books[k]
        if n not in options(b,self.rooms,self.block): raise ValueError("Unsuitable or unavailable")
        if self.api("assign",booking_id=b["booking_id"],room=self.rooms[n]["room"]) is not None:
            self.wait.pop(k,None)
            self.rooms[n]["occupied_by"]=k
            b["room"]=self.rooms[n]["room"]
            print("Assigned",k,n,b.get("comment"))
    def command(self,line):
        op,*args=line.split()
        n=args[0] if args else ""
        if op=="help": print(HELP)
        elif op=="show":
            for a,r in sorted(self.rooms.items()):
                print(a,r.get("occupied_by") or ("clean" if r["clean"] else "dirty"),
                      "blocked" if a in self.block else "")
            print("Waiting",self.wait,"Repairs",self.repairs,"Notice",self.alert)
        elif op=="pause": self.paused=True
        elif op=="go": self.paused=False
        elif op=="ack": self.alert=""
        elif op=="block": self.block.update(args)
        elif op=="floor": self.block.update(a for a,r in self.rooms.items() if str(r["floor"])==n)
        elif op=="open": self.block.difference_update(args)
        elif op=="offline": self.block.update(args); self.hold.update(args)
        elif op=="hold": self.hold.update(args)
        elif op=="resume": self.hold.difference_update(args)
        elif op=="clean": self.priority=n
        elif op=="repair" and n in self.rooms: self.repairs[n]=0
        elif op=="assign" and n in self.wait: self.assign(n,args[1])
        elif op=="move":
            who=self.rooms[n].get("occupied_by")
            if not who: raise ValueError("No occupant")
            k=str(who) if str(who) in self.books else next((i for i,b in self.books.items()
                    if i not in self.done and (b.get("guest")==who or str(b.get("room"))==n)),None)
            if k is None: raise ValueError("Unknown occupant")
            choices=options(self.books[k],self.rooms,self.block)
            self.assign(k,args[1] if len(args)>1 else choices[0])
            self.refresh()
        else: raise ValueError("Check command with help")
        print("Paused:",self.paused,"Blocked:",self.block)
    def act(self):
        self.check_inspection()
        now=minutes(self.api.clock)
        for k in list(self.wait):
            if now-self.arrivals.setdefault(k,now)>=30:
                print("Wait window elapsed",k)
                self.wait.pop(k)
                self.done.add(k)
        for n,k in plan({i:b for i,b in self.wait.items() if b.get("room_type")},self.rooms,self.block):
            self.assign(k,n)
        # A report may omit same-hour bookings. Allow a short window for fresh data.
        for k,b in list(self.wait.items()):
            if b.get("room_type"): continue
            age=now-self.arrivals[k]
            choices=options(b,self.rooms,self.block)
            if not choices: continue
            choices=[n for n in choices if int(self.rooms[n]["floor"])==1]
            if not choices: continue
            if "105" in choices:
                n="105"
            elif age>=10:
                # Use first floor only when access requirements are unknown
                # and prefer the largest available room for unknown party sizes.
                n=min(choices,key=lambda x:(-SIZE[self.rooms[x]["type"]],choices.index(x)))
            else: continue
            print("PROVISIONAL choice: missing size",k,n,"age",age)
            self.assign(k,n)
        waiting=tuple(self.wait)
        if waiting and waiting!=self.last_wait:
            print("WAITING - inspect with show:",waiting)
        self.last_wait=waiting
        for mid,d in sorted(list(self.mail.items()),key=lambda x:"safety" not in answer(x[1]["text"])["topics"]):
            reply=answer(d["text"])
            k=str(d["booking_id"])
            if "room_problem" in reply["topics"] and not re.search(r"dirty|bad smell",norm(d["text"])):
                self.pending_repairs[k]=int("safety" not in reply["topics"])
            print("Message",mid,d["text"],reply["topics"],"escalate",reply["escalate"])
            try:
                result=self.api("reply",message_id=mid,**reply)
            except OSError as err:
                print("Reply pending",mid,err)
                continue
            if result is not None: self.mail.pop(mid)
            else:
                d["_tries"]=d.get("_tries",0)+1
                if d["_tries"]>=3:
                    print("Check failed reply",mid)
                    self.mail.pop(mid)
        for k,priority in list(self.pending_repairs.items()):
            b=self.books.get(k,{})
            room=next((a for a,r in self.rooms.items() if str(r.get("occupied_by"))==k or
                       (b.get("guest") and r.get("occupied_by")==b["guest"])),str(b.get("room")))
            if room in self.rooms:
                if room!=self.busy: self.repairs[room]=min(self.repairs.get(room,1),priority)
                self.pending_repairs.pop(k)
        if self.repairs and not self.busy:
            n=min(self.repairs,key=self.repairs.get)
            if self.api("repair",room=self.rooms[n]["room"]) is not None:
                self.busy=n
                self.repairs.pop(n)
            else: self.repairs[n]+=1
        for n in sorted(self.dirty,key=lambda a:(a not in self.inspection,a!=self.priority)):
            if len(self.cleaning)>=2: break
            r=self.rooms.get(n)
            if not r or r.get("occupied_by") or r["clean"] or n in self.cleaning or n in self.hold: continue
            if self.api("clean",room=r["room"]) is not None:
                self.cleaning.add(n)
                if self.priority==n: self.priority=None

def read_commands(q):
    for line in sys.stdin:
        if line.strip(): q.put(line.strip())

def run():
    key=os.getenv("HOTEL_KEY") or getpass.getpass("Paste key (hidden), then Enter: ").strip()
    input("Ready. Start the day on the website, then press Enter here immediately. ")
    q=queue.Queue()
    threading.Thread(target=read_commands,args=(q,),daemon=True).start()
    day=Day(API(key))
    print(HELP)
    tick=0
    while True:
        try:
            if tick%6==0:
                status=day.api("status")
                print("Status",status)
                if status.get("finished") or status.get("ended") or status.get("done") or norm(status.get("status",status.get("state"))) in ("finished","done","ended","completed","closed"):
                    break
            day.events()
            now=minutes(day.api.clock)
            missing=any(not b.get("room_type") for b in day.wait.values())
            if day.need_report or now//60>day.report_at//60 or (missing and now-day.report_at>=7):
                try: day.report()
                except OSError as err:
                    day.need_report=False
                    day.report_at=now-3
                    print("Report delayed",err)
            day.refresh()
            while not q.empty():
                try: day.command(q.get())
                except Exception as err: print("Command failed:",err)
            if day.alert and time.monotonic()>day.remind:
                print("\aNOTICE:",day.alert,"PAUSED" if day.paused else "running")
                day.remind=time.monotonic()+12
            if not day.paused: day.act()
            tick+=1
            time.sleep(.45)
        except OSError as err:
            print("Retrying after network error:",err)
            time.sleep(.6)
        except Exception:
            traceback.print_exc()
            time.sleep(1)


def tests():
    import copy
    class Fake:
        clock="06:00"
        def __init__(self):
            self.posts=[]
            self.rooms=[dict(room=f*100+i,floor=f,type=("single","single","double","double","family")[i-1],
                             clean=True,occupied_by=None,cleaner_inside=False) for f in range(1,5) for i in range(1,6)]
            self.events=[]
        def __call__(self,path,**data):
            if path=="rooms": return {"rooms":copy.deepcopy(self.rooms)}
            if path=="bookings": return {"bookings":[dict(booking_id="A",room_type="single",step_free=False)]}
            if path.startswith("events?"): return {"events":self.events,"next":len(self.events)}
            self.posts.append((path,data))
            if path=="assign":
                for old in self.rooms:
                    if old["occupied_by"]==data["booking_id"]:
                        old.update(occupied_by=None,clean=False)
                r=next(x for x in self.rooms if x["room"]==data["room"])
                assert r["clean"] and not r["occupied_by"]
                r["occupied_by"]=data["booking_id"]
            return {"ok":True}
    api=Fake()
    d=Day(api)
    d.report()
    api.events=[dict(event_id=i,type=t,data=v) for i,(t,v) in enumerate([
        ("booking.changed",dict(booking_id="A",changes=dict(step_free=True,room_type="family"))),
        ("guest.arrived",dict(booking_id="A")),
        ("booking.created",dict(booking_id="B",room_type="family")),
        ("guest.arrived",dict(booking_id="B")),
        ("guest.arrived",dict(booking_id="C")),
        ("booking.cancelled",dict(booking_id="C"))])]
    d.events()
    d.report()
    d.refresh()
    d.act()
    d.events()
    assert d.books["A"]["room"]==105 and d.books["B"]["room"]!=105 and not d.wait
    assert options(dict(room_type="double",comment="third floor please"),d.rooms,set())[0]=="303"
    assert not options(dict(room_type="family",step_free=True),d.rooms,set())
    for i in [0,1,2,3,4]: api.rooms[i]["clean"]=False
    d.refresh()
    for i,k in enumerate(["A","B"]):
        d.handle("message.received",dict(message_id=i,booking_id=k,text="Broken tap, please fix"))
    d.act()
    assert [v["room"] for p,v in api.posts if p=="clean"]==[101,102]
    assert sum(p=="repair" for p,v in api.posts)==1
    d.handle("repair.finished",dict(room=105))
    d.act()
    assert sum(p=="repair" for p,v in api.posts)==2
    assert sum(p=="reply" for p,v in api.posts)==2
    assert answer("I want my money back")["escalate"]
    assert answer("Smoke and sparks from the broken heater")["escalate"]
    assert not answer("Loud music next door")["escalate"]
    assert "late_arrival" in answer("My flight is delayed")["topics"]
    assert "early_checkin" in answer("Can I check in early?")["topics"]
    assert "lost_property" in answer("I left my jacket")["topics"]
    d.command("floor 4")
    assert len(d.block)==5
    api=Fake()
    d=Day(api)
    d.refresh()
    d.handle("guest.arrived",{"booking_id":"X"})
    d.act()
    assert d.books["X"]["room"]==105
    d.handle("guest.arrived",{"booking_id":"Y","booking":{"room_type":"double","step_free":True}})
    d.act()
    assert d.books["Y"]["room"] in (103,104)
    d.handle("guest.arrived",{"booking_id":"Z"},"06:10")
    api.clock="06:41"
    d.act()
    assert "Z" not in d.wait
    assert "room_problem" in answer("Burning smell coming from a socket")["topics"]
    # Replay six arrivals with only IDs while 105 is occupied. This tests dispatch,
    # not the real guests' hidden requirements.
    api=Fake()
    api.rooms[4]["occupied_by"]="existing"
    d=Day(api)
    d.refresh()
    for idx in range(6):
        k="unknown"+str(idx)
        d.handle("guest.arrived",{"booking_id":k},"06:00")
    api.clock="06:12"
    d.act()
    assert len(d.wait)==2
    assert all(v["room"]<200 for p,v in api.posts if p=="assign")
    api=Fake()
    api.rooms[5]["occupied_by"]="G1"
    api.rooms[15]["occupied_by"]="G2"
    d=Day(api)
    d.refresh()
    api.clock="15:00"
    d.handle("notice",{"text":"Rooms 201 and 401 must be empty and clean at 17:13 and stay that way for one hour."})
    d.act()
    assert {v["room"] for p,v in api.posts if p=="clean"}=={201,401}
    for i in [5,15]: api.rooms[i]["clean"]=True
    api.clock="17:13"
    d.refresh()
    d.act()
    assert d.inspection_state=={"201":"ready","401":"ready"}
    api.clock="18:12"
    d.act()
    assert d.block=={"201","401"}
    api.clock="18:13"
    d.act()
    assert not d.block
    class Paged(Fake):
        def __call__(self,path,**data):
            if path=="bookings": return {"bookings":[{"booking_id":str(i)} for i in range(8)],"next_cursor":"abc"}
            if path=="bookings?cursor=abc": return {"bookings":[{"booking_id":"Olga","step_free":True,"room_type":"double"}],"next_cursor":None}
            return super().__call__(path,**data)
    d=Day(Paged())
    d.report()
    d.refresh()
    d.handle("guest.arrived",{"booking_id":"Olga"})
    d.act()
    assert d.books["Olga"]["room"] in (103,104)
    api=Fake()
    api.rooms[4]["occupied_by"]="existing"
    d=Day(api)
    d.refresh()
    d.handle("guest.arrived",{"booking_id":"A"})
    d.report()
    d.act()
    assert d.books["A"]["room_type"]=="single"
    d.handle("booking.created",{"booking_id":"U","details":{"room_type":"double","step_free":True}})
    d.handle("guest.arrived",{"booking_id":"U"})
    d.act()
    assert d.books["U"]["room"] in [103,104]
    assert answer("La ducha no funciona")["topics"]==["room_problem"]
    assert answer("Can we get in before check-in?")["topics"]==["early_checkin"]
    assert answer("I left my jacket in the breakfast area")["topics"]==["lost_property"]
    print("Offline checks passed. No network used.")

if __name__=="__main__":
    if "--test" in sys.argv: tests()
    else:
        try: run()
        except KeyboardInterrupt: print("Stopped locally.")

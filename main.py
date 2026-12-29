from machine import Pin, I2S, SDCard, WDT, RTC
from machine import reset
import network
import vfs
from time import sleep, time, localtime
from random import random,randint
import espnow
import asyncio
import sys
import json

# random extra 

world = None
Hopper = None
Conway = None
board = None
audiocount = None
logfile = sys.stdout

def timestamp():

    tt = localtime(time())
    return f"{tt[0]}/{tt[1]}/{tt[2]} {tt[3]:0>2}:{tt[4]:0>2}:{tt[5]:0>2}"

def choices(items,weights):
    total = sum(weights)
    k = random()*total
    for i,item in enumerate(items):
        if k<=sum(weights[:i+1]):
            return item

def currhour():
    return localtime(time())[3]

# defs for boards

class Board:

    def __init__(self,env,loc):

        self.sdcard = self.sddef()
        self.mount('/sd')
        self.PIR = self.Sensor("PIR",21)
        self.mac = None
        self.loc = loc
        self.role = "server" if loc == "nest" else "client"
        self.peers = {}
        self.env = env
        self.nextplay = []
        self.boottime = time()
        self.startNet()
        
    def sddef(self,slot=2,miso=5,mosi=6,sck=4,cs=7):
        return SDCard(slot=slot,miso=miso,mosi=mosi,sck=sck,cs=cs)
            
    def mount(self,dirpath):
        self.dirpath = dirpath
        vfs.mount(self.sdcard,dirpath)

    def startNet(self):
        gc.collect()
        gc.mem_free()
        sta = network.WLAN(network.STA_IF)
        sta.active(True)
        sta.disconnect()
        sta.config(channel=13,pm=sta.PM_NONE,txpower=2.0)  # set channel explicitly

        self.mac = sta.config('mac')

        self.e = espnow.ESPNow()
        self.e.config(rate=espnow.RATE_12M)
        self.e.active(True)

    def addPeers(self,*args):
        for peer in args: # peers are (name,mac) tuples
            self.e.add_peer(peer[1],channel=13)
            self.peers[peer[0]] = peer[1]

    def sendmsg(self,name,data):
        self.e.send(self.peers[name],encode(data))

        # the msg format is gonna be "category: event"
        # possible options:
        # (for clients to send to server) sensor:sensorname (only sent when activates)
        # for server to send to clients:
        # audio:[filenames]

    def getmsgs(self):
        while True:
            mac, msg = self.e.irecv(0)
            if mac is None:
                return
            self.msgread(mac,msg)

    def msgread(self,mac,msg):
        msg = msg.decode().split(':')

        if msg[0] == "sensor":
            if mac == self.mac:
                loc = "nest"
            else:
                loc = [loc for loc in self.peers if self.peers[loc]==mac][0]
            self.env.locations[loc].sensor = True

        elif msg[0] == "audio":
            self.nextplay = sorted([m for m in msg[1].split(',') if len(m)>0])[::-1]

    def updateSensors(self):

        for loc in self.env.locations:
            self.env.locations[loc].sensor = False

        if self.PIR.active:
            if self.role == "client":
                self.sendmsg("nest","sensor:sensor")
            else:
                self.msgread(self.mac,encode("sensor:sensor"))

        self.getmsgs()

    # order of operations for updates: first, check sensors and send sensor flags. then update pigeons based on those (and behaviours). then figure out new pigeon locations if any and send audio info (and reset intruders)

    async def playnext(self):
        if len(self.nextplay)>0:
            await playwav(self.wavplayer,self.nextplay)

    def distributeSound(self):

        places = {loc:"" for loc in self.env.locations}

        for pigeon in [Conway,Hopper]:
            ploc = pigeon.where.where.name
            pact = pigeon.curraction

            if pact in ("flying1","walking1"):
                prev = pigeon.prevloc.name
                trackname = f"{self.dirpath}/{pigeon.audiotrack(pact)}"
                places[ploc] += trackname.replace(".pcm","in.pcm")+","
                places[prev] += trackname.replace(".pcm","out.pcm")+","
                pigeon.curraction = 0

            else:
                if pact in audiocount[pigeon.name]:
                    places[ploc] += f"{self.dirpath}/{pigeon.audiotrack(pact)},"

        for place in places:
            if place != "nest":
                self.sendmsg(place,"audio:"+places[place])
            else:
                self.msgread(self.mac,encode("audio:"+places[place]))

    async def updateSound(self):

        self.getmsgs()
        await self.playnext()

    class Sensor:

        def __init__(self,name,pin):
            self.name = name
            self.pin = pin
            self.gpio = Pin(pin,mode=Pin.IN)

        @property
        def active(self):
            return self.gpio.value()==1

# defs for pigeons

class Location:

    def __init__(self,name,prep,inertia,board=None):
        self.name = name
        self.prep = prep
        self.inertia = inertia
        self.sensor = False
        self.sensor0 = False
        self.intruders = False
        self.intrudersarrived = -1
        self.intrudersleft = -1
        self.board = board

    def sameas(self,loc):
        return self.name == loc.name
        
    @property
    def hasintruders(self):
        return self.intruders

    @property
    def howlong(self):
        return time()-self.intrudersarrived if self.intruders else -1

    @property
    def lastseen(self):
        return time()-self.intrudersleft if not self.intruders else -1

class Environment:

    def __init__(self):

        self.hour = currhour()
        self.sleeptime = False
        self.timestep = 5
        self.locations = {}

    def addlocs(self,locs):
        for loc in locs:
            self.locations[loc.name] = loc

    @property
    def safe(self):
        return any([self.locations[loc].hasintruders for loc in self.locations])

    @property
    def safetime(self):
        return min([self.locations[loc].lastseen for loc in self.locations])

    def update(self):

        self.hour = currhour()
        for loc in self.locations.values():

            # if loc.sensor:
            #     if not loc.intruders:
            #         loc.intrudersarrived = time()
            #     loc.intruders = True

            if loc.sensor0:
                if loc.sensor:
                    if not loc.intruders:
                        loc.intrudersarrived = time()
                    loc.intruders = True
                    
                else:
            # if not loc.sensor:
                    if loc.intruders:
                        loc.intrudersleft = time()
                    loc.intruders = False

            loc.sensor0 = loc.sensor

        # self.sleeptime = True if (self.hour>21 or self.hour<9) else False
        self.sleeptime = False

class TimeFunction:

    def __init__(self,a=1,inverse=False,c=60):

        self.a = a
        self.c = c
        self.inverse = inverse

    def default(self,t):
        return (t/self.c)**2/((t/self.c)**2+self.a)

    def calc(self,t):
        return max(0,1-self.default(t)) if self.inverse else min(1,self.default(t))

class Helpers:

    def emptyaction():
        pass

    def returner(input):
        return input

    def zero(input):
        return 0

    def halve(input):
        return input/2

class Action:

    class Wrapper:

        def __init__(self,func,parent,args,var,varhost,varsetfunc,stopongoing):
            self.parent = parent
            self.varset = False
            if var is not None:
                self.varset = True
                self.varsetfunc = varsetfunc
                self.varhost = varhost
                self.var = var
            self.stopongoing = stopongoing
            self.func = func
            self.args = args

        def wrap(self):
            if self.stopongoing:
                for ongoing in self.parent.ongoing:
                    if ongoing.active:
                        ongoing.stopaction.fireAction()
            
            if self.varset:
                currvar = getattr(self.varhost,self.var)
                var = self.varsetfunc(currvar)
                setattr(self.varhost,self.var,var)
            
            if self.args is not None:
                self.func(*self.args)
            
            else:
                self.func()


    class Ongoing:

        def __init__(self,parent,verb,uppable=False,maxup=1,intensity=0):
            self.starttime = -1
            self.active = False
            self.startaction = None
            self.stopaction = None
            self.intensity = intensity
            self.parent = parent
            self.verb = verb
            self.uppable = uppable
            self.maxup = maxup

        def start(self):
            self.starttime = time()
            self.active = True
            self.intensity = 1
            self.parent.curraction = f"{self.verb}ing{self.intensity}"

        def stop(self):
            print(f"{self.verb}ed for {self.howlong:.0f}s.",file=logfile)
            self.starttime = -1
            self.active = False
            self.intensity = 0
            self.parent.curraction = 0

        def up(self):
            if self.intensity < self.maxup:
                self.intensity += 1
                self.parent.curraction = f"{self.verb}ing{self.intensity}"

        @property
        def canup(self):
            return self.intensity < self.maxup

        @property
        def startP(self):
            try:
                return self.startaction.prob
            except:
                print("Define the start trigger first")

        @property
        def stopP(self):
            try:
                return self.stopaction.prob
            except:
                print("Define the stop trigger first")

        @property
        def howlong(self):
            return time()-self.starttime if self.active else -1

    class ActionParams:

        def __init__(self,*args,**kwargs):
            self.weight = kwargs.get("weight",None) # either constant value or (host,label) pair or None
            self.const = False if isinstance(self.weight,tuple) else True # true or false
            self.mult = True if "mult" in args else False
            self.inverse = True if "inverse" in args else False
            self.boolean = True if "condition" in kwargs else False
            self.prereq = True if "prereq" in args else False
            self.condition = kwargs.get("condition",None) # list of (host,label) pairs
            if isinstance(self.condition,tuple):
                self.condition = [self.condition]
            self.factor = kwargs.get("factor",None)
            self.name = kwargs.get("name",None)

        def getweight(self):
            if self.const:
                return self.weight
            else:
                weight = getattr(self.weight[0],self.weight[1])
                if self.factor is not None:
                    weight *= self.factor
                return weight
        
        def getcondition(self):

            condition = True

            if self.boolean:
                condlist = self.condition

                for condparm in condlist:
                    if len(condparm) == 2:
                        condval = getattr(condparm[0],condparm[1])
                    else:
                        if isinstance(condparm[2],list):
                            condval = getattr(condparm[0],condparm[1])(*condparm[2])
                        else:
                            condval = getattr(condparm[0],condparm[1])(condparm[2])
                    condition = condition and condval

            return not condition if self.inverse else condition 

        def calc(self,input):

            if self.boolean and not self.getcondition():

                    if self.prereq:
                        return 0
                    else:
                        return input

            if self.weight is not None:
                weight = self.getweight()
                if self.mult:
                    return input*weight
                else:
                    return input+weight
            
            return input

    class Punctual:

        def __init__(self,**kwargs):
            plist = kwargs.get("params",[])
            self.params = [Action.ActionParams(*param[0],**param[1]) for param in plist]

            base = kwargs.get("base",0)
            if isinstance(base,(float,int)):
                self.baseconst = True
                self.base = base
            else:
                self.baseconst = False
                if isinstance(base,tuple):
                    self.basehost,self.baselabel = base
                else:
                    self.basehost = base
                    self.baselabel = "value"

            self.inverse = kwargs.get("inverse",False)
            self.action = None
            self.actionarg = None
            self.actionoutput = ""
            self.name = kwargs.get("name","")
            self.manval = None

        def addParam(self,param,prepend=False):
            ap = Action.ActionParams(*param[0],**param[1])
            if prepend:
                self.params.insert(0,ap)
            else:
                self.params.append(ap)

        @property
        def val(self):
            if self.manval is not None:
                return self.manval

            rawval = getattr(self.basehost,self.baselabel) if hasattr(self,"basehost") else self.base
            return 1-rawval if self.inverse else rawval

        @val.setter
        def val(self,manval):
            if self.name != "idle":
                print("Don't do this you're overwriting a dynamic value")
            self.manval = manval

        @property
        def prob(self):
            val = self.val
            for param in self.params:
                val = param.calc(val)
            return max(0,val)

        def setAction(self,status,**kwargs):

            func = kwargs.get("func",Helpers.emptyaction())
            args = kwargs.get("args",None)
            parent = kwargs.get("parent",None)
            var = kwargs.get("var",None)
            varset = True if var is not None else False
            stopongoing = kwargs.get("stopongoing",False)
            varhost = kwargs.get("varhost",None)
            varsetfunc = kwargs.get("varsetfunc",Helpers.returner)
            self.action = Action.Wrapper(func,parent,args,var,varhost,varsetfunc,stopongoing)
            self.actionoutput = status

        def fireAction(self):
            if self.action is not None:
                print(self.actionoutput,file=logfile)
                self.action.wrap()
            else:
                print("no action assigned to "+self.name)

def setTriggers(ongoing,start,stop,stopfactor,**kwargs):

    ongoing.startaction = start
    ongoing.stopaction = stop

    start.setAction(f"{ongoing.parent.name} starts {ongoing.verb}ing.",func=ongoing.start,parent=ongoing.parent,stopongoing=kwargs.get("stopongoing",False))
    start.addParam((["prereq","inverse"],dict(condition=(ongoing,"active"))))

    stop.setAction(f"{ongoing.parent.name} stops {ongoing.verb}ing.",func=ongoing.stop,varhost=ongoing.parent,var=kwargs.get("var",None),varsetfunc=kwargs.get("varsetfunc",Helpers.returner))

    stop.addParam(([],dict(weight=(ongoing,"howlong"),factor=stopfactor)))
    stop.addParam((["prereq"],dict(condition=(ongoing,"active"))))

    if ongoing.uppable:
        up = kwargs.get("up")
        ongoing.upaction = up
        up.setAction(f"{ongoing.parent.name} starts {ongoing.verb}ing louder.",func=ongoing.up)
        up.addParam((["prereq"],dict(condition=(ongoing,"active"))))

class Pigeon:

    class Where:

        def __init__(self,parent):
            self.where = None
            self.arrived = -1
            self.parent = parent
        
        def goto(self,where,init=False):

            self.parent.prevloc = self.where
            if not init:
                self.parent.curraction = "flying1" if self.parent.fly else "walking1"
            self.where = where
            self.arrived = time()

        @property
        def howlong(self):
            return(time() - self.arrived)

    class Timer:
        
        def __init__(self,timefunc,param,holder):
            self.timefunc = timefunc
            self.param = param
            self.holder = holder
        
        @property
        def value(self):
            return self.timefunc.calc(getattr(self.param,self.holder))

    @property
    def lastsleep(self):
        return self.timers["lastsleep"]

    @lastsleep.setter
    def lastsleep(self,value):
        self.timers["lastsleep"] = value

    @property
    def lastfood(self):
        return self.timers["lastfood"]

    @lastfood.setter
    def lastfood(self,value):
        self.timers["lastfood"] = value

    @property
    def restless(self):
        return self.timers["restless"]
    
    @restless.setter
    def restless(self,value):
        self.timers["restless"] = value

    def __init__(self,name):
        self.name = name
        self.spouse = None
        self.calling = None
        self.showy = 0
        self.angry = 0.5
        self.needy = 0.5
        self.follower = 0.2
        self.where = self.Where(self)
        self.prevloc = None
        self.curraction = 0
        self.timers = {"lastsleep":0,"lastfood":0,"hunger":0,"restless":0}
        self.relocs = {}
        self.fly = True
        self.lastsave = time()

        self.tired = self.Timer(TimeFunction(5000),self,"lastsleep")
        self.restlessness =  self.Timer(TimeFunction(300),self,"restless")
        self.hunger = self.Timer(TimeFunction(700),self,"lastfood")

    def audiotrack(self,action):
        
        return f'audio/{self.name}/{action}/{randint(1,int(audiocount[self.name][action])):0>2}.pcm'

    def settings(self):

        self.triggers = {}

        idle = Action.Punctual(name="idle")
        idle.setAction(f"{self.name} does nothing.",func=Helpers.emptyaction)
        self.triggers["idle"] = idle

        self.sleeping = Action.Ongoing(parent=self,verb="sleep")
        self.calling = Action.Ongoing(parent=self,verb="call",uppable=True,maxup=3)
        self.eating = Action.Ongoing(parent=self,verb="eat")
        self.preening = Action.Ongoing(parent=self,verb="preen")
        self.dancing = Action.Ongoing(parent=self,verb="danc")
        self.cooing = Action.Ongoing(parent=self,verb="coo",uppable=True,maxup=2)
        self.preeningS = Action.Ongoing(parent=self,verb="spouse-preen")
        self.yelling = Action.Ongoing(parent=self,verb="yell",uppable=True,maxup=2)

        setTriggers(self.sleeping,
            Action.Punctual(name="startsleep",params=[
            ([],
            dict(weight=3,condition=(world,"sleeptime"))),
            ([],
            dict(weight=(self.tired,"value"))),
            ([],
            dict(condition=(self,"wary"),weight=-0.3)),
            (["prereq","inverse"],
            dict(condition=(self.eating,"active"))),
            (["prereq","inverse"],
            dict(condition=(self.calling,"active")))
            ]),
            Action.Punctual(name="stopsleep",params=[
            ([],
            dict(condition=(self,"threatened"),weight=1)),
            ([],
            dict(weight=-0.9,condition=(world,"sleeptime"))),
            ]),0.01,var="lastsleep",varsetfunc=Helpers.zero,stopongoing=True)

        setTriggers(self.cooing,Action.Punctual(name="startcoo",params=[
            ([],
            dict(weight=(self,"isSpouseHere"),factor=0.3)),
            ([],
            dict(condition=(self,"beingpreened"),weight=0.8)),
            ([],
            dict(condition=(self,"wary"),weight=-0.2)),
            (["prereq","inverse"],
            dict(condition=(self,"blocking")))
        ]),Action.Punctual(name="stopcoo",params=[
            # (["inverse"],
            # dict(condition=(self,"beingpreened"),weight=1)),
            # ([],
            # dict(condition=(self,"isSpouseHere"),weight=1))
        ]),0.05,
        up=Action.Punctual(name="upcoo",params=[
            (["inverse"],
            dict(condition=(self,"beingpreened"),weight=0.5)),
            (["prereq"],
            dict(condition=(self.calling,"canup")))
        ]))

        setTriggers(self.eating,Action.Punctual(name="starteat",params=[
            ([],
            dict(weight=(self.hunger,"value"))),
            (["prereq"],
            dict(condition=(self,"amIhere",world.locations["food"]))),
            (["prereq","inverse"],
            dict(condition=(self,"blocking")))
            ]),Action.Punctual(name="stopeat"),0.05,var="lastfood",varsetfunc=Helpers.zero)

        setTriggers(self.preening,Action.Punctual(name="startpreenself",params=[
            ([],
            dict(weight=(self.restlessness,"value"))),
            (["prereq","inverse"],
            dict(condition=(self,"blocking")))
        ]),Action.Punctual(name="stoppreenself"),0.5,var="restless",varsetfunc=Helpers.halve)

        setTriggers(self.yelling,
            Action.Punctual(name="startyell",params=[
                ([],
                dict(weight=(self,"angry"),factor=0.5)),
                (["prereq"],
                dict(condition=[(self,"amIhere",world.locations["nest"]),(self,"threatened")],weight=0.5))
            ]),Action.Punctual(name="stopyell",params=[
                (["inverse"],
                dict(condition=(self,"threatened"),weight=20))
            ]),0.001,stopongoing=True,up=Action.Punctual(name="upyell",params=[(
                [],dict(weight=(self,"threattime"),factor=0.1))
                ]))

    def settings2(self):
        # this block gets run separately bc of dependence on spouse ongoings

        setTriggers(self.dancing,Action.Punctual(name="startdance",params=[
            ([], # condition just for conway which lets him dance when *he* just arrives and hopper's been yelling
            dict(condition=[(self,"justLanded"),(self.spouse.calling,"active")],weight=(self,"showy"),factor=0.2)),
            (["inverse"],
            dict(condition=(self,"isSpouseHere"),weight=0.01)),
            ([],
            dict(condition=[(self,"isSpouseHere"),(self.spouse,"justLanded"),(self.calling,"active")],weight=(self,"showy"),factor=0.5)),
            (["prereq","inverse"],
            dict(condition=(self.sleeping,"active")))
            ]),Action.Punctual(name="stopdance"),0.5,stopongoing=True)

        setTriggers(self.calling,Action.Punctual(name="startcall",params=[
            (["inverse"],
            dict(condition=(self,"isSpouseHere"),weight=(self,"needy"),factor=0.5)),
            (["prereq","inverse"],
            dict(condition=(self,"blocking")))
            ]),
        Action.Punctual(name="stopcall",params=[
            ([],
            dict(condition=(self,"isSpouseHere"),weight=5))
            ]),0.01,
        up=Action.Punctual(name="upcall",params=[
            ([],
            dict(weight=(self.calling,"howlong"),factor=0.01)),
            ([],
            dict(weight=(self.spouse.calling,"active"),factor=0.1)),
            (["prereq","inverse"],
            dict(condition=(self,"isSpouseHere"))),
            (["prereq"],
            dict(condition=(self.calling,"canup"))),
            (["prereq","inverse"],
            dict(condition=(self,"blocking")))
            ]))

        setTriggers(self.preeningS,Action.Punctual(name="startpreenspouse",params=[
            ([],
            dict(condition=(self.spouse.cooing,"active"),weight=0.2)),
            ([],
            dict(weight=0.05)),
            ([],
            dict(condition=(self,"wary"),weight=-0.5)),
            (["prereq"],
            dict(condition=(self,"isSpouseHere"))),
            (["prereq","inverse"],
            dict(condition=(self,"blocking")))
            ]),Action.Punctual(name="stoppreenspouse",params=[
                (["inverse"],
                dict(condition=(self,"isSpouseHere"),weight=10))
            ]),0.05)

        self.ongoing = [self.sleeping,self.calling,self.eating,self.preening,self.dancing,self.preeningS,self.cooing,self.yelling]

        for ongoing in self.ongoing:
            self.triggers[ongoing.startaction.name] = ongoing.startaction
            if ongoing.uppable:
                self.triggers[ongoing.upaction.name] = ongoing.upaction
            self.triggers[ongoing.stopaction.name] = ongoing.stopaction
        
        for loc in world.locations.values():
            self.relocs["goto"+loc.name] = Action.Punctual(params=[
            ([],
            dict(weight=(self.restlessness,"value"),factor=1)
            ),
            ([],
            dict(condition=[(self,"amIhere",[world.locations["nest"],True]),(self,"threatened")],weight=0.7)),
            ([],
            dict(weight=(self,"inertia"),factor=-0.2)
            ),
            ([],
            dict(condition=(self.spouse,"amIhere",loc),weight=(self,"follower"),factor=0.2)),
            ([],
            dict(condition=[(self.spouse,"amIhere",loc),(self.spouse.calling,"active")],weight=0.1)),
            (["prereq","inverse"],
            dict(condition=(self,"amIhere",loc),name="locationcheck")),
            (["prereq","inverse"],
            dict(condition=[(self,"amIhere",world.locations["nest"]),(self,"threatened")])),
            (["prereq","inverse"],
            dict(condition=(self.sleeping,"active"))
            )],name="goto"+loc.name)
            self.relocs["goto"+loc.name].setAction(f"{self.name} is going to the {loc.name}.",func=self.where.goto,parent=self,args=[loc],stopongoing=True,varhost=self,var="restless",varsetfunc=Helpers.zero)

        self.relocs["gotofood"].addParam(([],dict(weight=(self.hunger,"value"),factor=0.5,name="hungercheck")),prepend=True)

        self.relocs["gotonest"].addParam(([],dict(condition=(world.locations["nest"],"hasintruders"),weight=2)),prepend=True)

        # logic for intruders: if not in nest, then high chance of leaving and going somewhere where there aren't intruders. if in nest, then 0 chance of leaving and high chance of yelling
        # compound condition for the former: not in nest + here has intruders <=> 
        # [(self,"amIhere",world.locations["nest"],True),(self,"threatened")]
        # in nest + here has intruders needs to zero out the chance of going anywhere, so it goes on all gotos

        self.triggers = self.triggers | self.relocs

    @property
    def isSpouseHere(self):
        return self.where.where == self.spouse.where.where

    @property
    def justLanded(self):
        return self.where.howlong < 10;

    @property
    def inertia(self):
        return self.where.where.inertia

    @property
    def beingpreened(self):
        return self.spouse.preeningS.active
    
    @property
    def blocking(self):
        return (self.yelling.active or self.sleeping.active)

    @property
    def whereamI(self,passprop=None):
        if passprop is not None:
            return self.where.where.passprop

        return self.where.where

    @property
    def threatened(self):
        return(self.where.where.hasintruders)

    @property
    def threattime(self):
        return(self.where.where.howlong)

    @property
    def wary(self):
        return True if (world.safetime < 5 or self.where.where.lastseen < 10) else False

    def amIhere(self,loc,inverse=False):
        condition = self.where.where == loc
        return condition if not inverse else not condition

    def savetofile(self):
        status = {"where":self.where.where.name,"lastsleep":self.lastsleep,"lastfood":self.lastfood,"restless":self.restless}

        with open(f"{self.name}_status.json","w") as file:
            json.dump(status,file)
        
        self.lastsave = time()

    def readfromfile(self):

        try:
            with open(f"{self.name}_status.json") as file:
                status = json.load(file)
        except:
            with open(f"{self.name}_status_init.json") as file:
                status = json.load(file)

        self.where.goto(world.locations[status["where"]],init=True)
        self.lastsleep = status["lastsleep"]
        self.lastfood = status["lastfood"]
        self.restless = status["restless"]

    def update(self):
        # update internal values
        if not self.sleeping.active:
            self.lastsleep += world.timestep

        if not self.eating.active:
            self.lastfood += world.timestep

        self.restless += world.timestep

        print(f"{self.name} is {self.where.where.prep} the {self.where.where.name}.",file=logfile)

        for state in self.ongoing:
            if state.active:
                print(f"{self.name} is {state.verb}ing",end="",file=logfile)
                print(f" at intensity {state.intensity}." if state.uppable else ".",file=logfile)
        
        # recalc and assemble probability values for triggers, relocations, punctual actions
        # for now, select one random action from weighted table. maybe make more complex later

        actionprob = sum([self.triggers[t].prob for t in self.triggers if t != "idle"])
        self.triggers["idle"].val = max(0,1-actionprob)

        actions,probs = zip(*[(self.triggers[t],self.triggers[t].prob) for t in self.triggers])
        for t in self.triggers:
            if self.triggers[t].prob > 0.01:
                print(f"{self.triggers[t].name:<20}{self.triggers[t].prob*100:.1f}%",file=logfile)
        whichAction = choices(actions,probs)

        whichAction.fireAction()

        if self.curraction in ("walking1","flying1") or time()-self.lastsave > 60:
            self.savetofile()

# setup

def wavplayer():

    gc.collect()
    return I2S(0,sck=Pin(1),ws=Pin(3),sd=Pin(0),mode=I2S.TX,bits=32,format=I2S.MONO,rate=44100,ibuf=32000)

def getwav(fname):

    wav = open(fname,'rb')
    buffer = bytearray(2048)

    return wav,buffer

async def playwav(device,files):

    swriter = asyncio.StreamWriter(device)

    if isinstance(files,list) and len(files)>1:
        fname1,fname2 = files
        fname1 = fname1.split('/')
        fname2 = fname2.split('/')
        p1 = fname1[3]+fname1[4]
        p2 = fname2[3]+fname2[4]

        infix1 = 'in' if 'in.' in fname1[5] else 'out' if 'out.' in fname1[5] else ''
        infix2 = 'in' if 'in.' in fname2[5] else 'out' if 'out.' in fname2[5] else ''
        doubleact = fname1[4]+fname2[4]
        extra = audiocount["mixed"][doubleact] if doubleact in audiocount["mixed"] else 0
        count = min(int(audiocount[fname1[3]][fname1[4]]),int(audiocount[fname2[3]][fname2[4]]))+extra
        fname = f'sd/audio/mixed/{p1}/{p2}/{randint(1,count):0>2}{infix1}{infix2}.pcm'
    else: 
        fname = files[0]

    print("trying to play "+fname,file=logfile)

    wav,buffer = getwav(fname)

    while True:
            numread = wav.readinto(buffer)

            numwritten = 0

            if numread <= 0:
                break
            
            shift = 1 if 'yelling' in fname or 'dancing' in fname or 'calling3' in fname else 2
            # shift = 1
            device.shift(buf=buffer,bits=32,shift=shift)
            swriter.write(buffer[:numread])
            await swriter.drain()
            
    wav.close()

def encode(string):
    b = bytearray()
    b.extend(string)
    return b

async def globalUpdate():
    board.updateSensors()
    await asyncio.sleep(2)
    world.update()
    Hopper.update()
    Conway.update()
    board.distributeSound()

    return True

async def playsound():
    await board.updateSound()
    return True

async def timer():
    await asyncio.sleep(5)
    return True
    
async def main():

    global world,board,Hopper,Conway,audiocount,logfile

    with open('time') as file:
        tt = tuple(json.load(file))

    rtc = RTC()
    rtc.datetime(tt)

    world = Environment()

    board = Board(world,"nest")

    board.wavplayer = wavplayer()

    with open('audiocount.json') as file:
        audiocount = json.load(file)

    # logfile = open("/sd/pigeons.log",'a')

    board.addPeers(("perch",b'\x9c\xcc\x01\x99}\x8c'),("food",b'\x10\x00;\xb0\xde\xd8'))

    dog = WDT(timeout=60000)

    Nest = Location("nest","in",1)
    Perch = Location("perch","on",0.5)
    Food = Location("food","at",0)

    world.addlocs([Nest,Perch,Food])

    world.update()

    Conway = Pigeon("Conway")
    Hopper = Pigeon("Hopper")

    Hopper.spouse = Conway
    Conway.spouse = Hopper

    Conway.showy = 1
    Conway.needy = 0.7
    Conway.follower = 0.5
    Hopper.angry = 1
    Conway.fly = False

    Hopper.settings()
    Conway.settings()

    Hopper.settings2()
    Conway.settings2()

    Hopper.readfromfile()
    Conway.readfromfile()
    
    while True:
        dog.feed()
        if time()-board.boottime > 3600:
            with open('time','w') as file:
                json.dump(rtc.datetime(),file)
            reset()
        # try:
        print(timestamp(),file=logfile)
        await asyncio.gather(
            globalUpdate(),
            playsound(),
            timer()
            )
            # logfile.close()
            # logfile = open("/sd/pigeons.log",'a')
        # except (KeyboardInterrupt, Exception) as e:
        #     print('caught exception {} {}'.format(type(e).__name__, e),file=logfile)
        #     logfile.close()
        #     break

loop = asyncio.get_event_loop()
loop.run_until_complete(main())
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
        sta = network.WLAN(network.STA_IF)
        sta.active(True)
        sta.disconnect()
        sta.config(channel=13,pm=sta.PM_NONE,txpower=2.0)  # Set channel explicitly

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

        if msg[0] == "audio":
            self.nextplay = sorted([m for m in msg[1].split(',') if len(m)>0])[::-1]

    def updateSensors(self):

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
            # return False

# defs for pigeons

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
            getnumber = 1
                    
        self.sleeptime = True if (self.hour>21 or self.hour<7) else False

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
        count = min(int(audiocount[fname1[3]][fname1[4]]),int(audiocount[fname2[3]][fname2[4]]))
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

    return True

async def playsound():
    await board.updateSound()
    return True

async def timer():
    await asyncio.sleep(5)
    return True
    
async def main():

    global world,board,audiocount,logfile

    with open('time') as file:
        tt = tuple(json.load(file))

    rtc = RTC()
    rtc.datetime(tt)

    world = Environment()

    board = Board(world,"food")

    board.wavplayer = wavplayer()

    with open('audiocount.json') as file:
        audiocount = json.load(file)

    board.addPeers(("nest",b'\x10\x00;\xb1\xa3\xbc'))

    dog = WDT(timeout=60000)
    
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
        # except (KeyboardInterrupt, Exception) as e:
        #     print('caught exception {} {}'.format(type(e).__name__, e),file=logfile)
        #     logfile.close()
        #     break

loop = asyncio.get_event_loop()
loop.run_until_complete(main())
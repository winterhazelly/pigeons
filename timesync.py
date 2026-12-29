import json
from machine import RTC

rtc = RTC()

with open('time','w') as file:
    json.dump(rtc.datetime(),file)
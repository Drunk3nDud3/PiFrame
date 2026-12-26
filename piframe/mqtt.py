"""Optional MQTT discovery. Never publish filenames, location or NAS credentials."""
import json
import logging
import threading
import paho.mqtt.client as mqtt

log=logging.getLogger(__name__)
SWITCHES={"display":("Bildanzeige","display"),"playing":("Diashow","play"),"overlay":("Bildinformationen","overlay")}
BUTTONS={"next":"Nächstes Bild","previous":"Vorheriges Bild","scan":"Ordner aktualisieren"}

class Bridge:
    def __init__(self, store, engine, config):
        self.store,self.engine,self.config=store,engine,config
        self.ident=store.config()["device_id"]
        self.root=f"piframe/{self.ident}"
        self.connected=False
        self.client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id=f"piframe-{self.ident}")
        if config["username"]:
            self.client.username_pw_set(config["username"],config["password"])
        if config["tls"]:
            self.client.tls_set()
        self.client.will_set(self.root+"/availability","offline",qos=1,retain=True)
        self.client.on_connect=self.on_connect
        self.client.on_disconnect=self.on_disconnect
        self.client.on_message=self.on_message
        self.discovery_key=None
        self.last_state=None

    def start(self):
        self.client.connect_async(self.config["host"],self.config["port"],keepalive=45)
        self.client.loop_start()

    def stop(self):
        if self.connected:
            self.client.publish(self.root+"/availability","offline",qos=1,retain=True)
        self.client.disconnect()
        self.client.loop_stop()

    def on_connect(self,client,userdata,flags,reason_code,properties):
        if reason_code.is_failure:
            log.warning("MQTT connection refused")
            return
        self.connected=True
        client.subscribe(self.root+"/command/+",qos=1)
        client.publish(self.root+"/availability","online",qos=1,retain=True)
        self.discovery_key=None
        self.last_state=None
        self.publish()

    def on_disconnect(self,client,userdata,flags,reason_code,properties):
        self.connected=False

    def discovery(self,component,key,name,extra):
        payload={"name":name,"unique_id":f"piframe_{self.ident}_{key}",
                 "availability_topic":self.root+"/availability",
                 "device":{"identifiers":[f"piframe_{self.ident}"],"name":self.config["name"],
                           "manufacturer":"PiFrame","model":"Network photo frame"},
                 "origin":{"name":"PiFrame","url":"https://github.com/Drunk3nDud3/PiFrame"},
                 **extra}
        self.client.publish(f"homeassistant/{component}/piframe_{self.ident}/{key}/config",
                            json.dumps(payload),qos=1,retain=True)

    def publish(self):
        if not self.connected:
            return
        s=self.engine.state()
        # Album names and photo metadata can be sensitive; do not send them in the alpha.
        if self.discovery_key!=self.config["name"]:
            for key,(title,command) in SWITCHES.items():
                self.discovery("switch",key,title,{"state_topic":self.root+"/state",
                    "command_topic":self.root+"/command/"+command,
                    "value_template":"{{ value_json."+key+" }}","payload_on":"ON","payload_off":"OFF"})
            for key,title in BUTTONS.items():
                self.discovery("button",key,title,{"command_topic":self.root+"/command/"+key,"payload_press":"PRESS"})
            self.discovery("number","interval","Bilddauer",{"state_topic":self.root+"/state",
                "value_template":"{{ value_json.interval }}","command_topic":self.root+"/command/interval",
                "min":5,"max":600,"step":1,"unit_of_measurement":"s","mode":"box"})
            self.discovery("sensor","count","Fotos",{"state_topic":self.root+"/state","value_template":"{{ value_json.count }}"})
            self.discovery_key=self.config["name"]
        data={"display":"ON" if s["display"] else "OFF","playing":"ON" if s["playing"] else "OFF",
              "overlay":"ON" if s["settings"]["overlay"] else "OFF",
              "interval":s["settings"]["interval"],"count":s["count"]}
        if data!=self.last_state:
            self.client.publish(self.root+"/state",json.dumps(data),qos=1,retain=True)
            self.last_state=data

    def on_message(self,client,userdata,msg):
        if msg.retain:
            return
        command=msg.topic.removeprefix(self.root+"/command/")
        if "/" in command:
            return
        try:
            value=msg.payload.decode("utf-8")
            if command in ("display","play","overlay") and value in ("ON","OFF"):
                self.engine.control(command,value=="ON")
            elif command in BUTTONS and value=="PRESS":
                self.engine.control(command)
            elif command=="interval":
                self.engine.control("interval",int(value))
            else:
                return
            self.publish()
        except (ValueError,TypeError,UnicodeError):
            return
        except Exception as exc:
            log.warning("MQTT command failed (%s)",type(exc).__name__)

def start_mqtt(store,engine):
    def loop():
        bridge=None
        active=None
        try:
            while not engine.closed.wait(2):
                config=store.config()["mqtt"]
                if config!=active:
                    if bridge:
                        bridge.stop()
                        bridge=None
                    active=config
                    if config["enabled"]:
                        try:
                            bridge=Bridge(store,engine,config)
                            bridge.start()
                        except Exception as exc:
                            log.warning("MQTT start failed (%s)",type(exc).__name__)
                if bridge:
                    bridge.publish()
        finally:
            if bridge: bridge.stop()
    threading.Thread(target=loop,daemon=True,name="mqtt-supervisor").start()

import copy
import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("optout_reboot_audit", Path(__file__).with_name("optout_reboot_audit.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

T = 1800000000000


def fixtures():
    anchor = dict(base="a"*64, overlay=[17, 320], nonces=["e"*32,"f"*32],
                  subject_due=T, sentinel_due=T+60000, uid=1001)
    def snap(t, mono, posted=1):
        return dict(db=["9"*32, 11], digest=("4" if posted else "3")*64,
                    utc=T+t, mono=mono, schedules=2, posted_rows=posted, posted_entries=posted,
                    sentinel_rows=0, sentinel_entries=0, sentinel_due=T+60000, sentinel_paused=False)
    def epoch(n):
        return dict(nonce=anchor["nonces"][n], boot=str(7+n)*32, overlay=[17,320],
                    uid=1001, base="a"*64, lossless=True, workbench_closed=True,
                    poweroff=True, manager_active=True)
    def window(a,b,ori):
        return dict(first=a, last=b, timer_disabled=True, timer_inactive=True, service_inactive=True,
                    consent_absent=True, queued_jobs=0, triggers=0, activations=0, origin=ori)
    r = dict(version="dusk.optout.consistency.v1", base_after=anchor["base"], first_boot=epoch(0), second_boot=epoch(1),
             before=snap(-30000, 10000, 0), positive=snap(5000, 45000),
             control=dict(subject_due=T, trigger_mono=41000, start_mono=41100, exit_mono=41400, normal_success=True, timer_owned=True),
             optout=dict(actions=["unlink-consent-marker","user-disable-now-timer"], success=True, drained=True, reconfigure_after_second_boot=False),
             first_window=window(snap(7900,47900),snap(71000,111000),"after-drain"),
             second_window=window(snap(155000,24000),snap(191300,60300),"manager-start"))
    return anchor,r


class OptOut(unittest.TestCase):
    def test_accept(self):
        a,r=fixtures()
        frozen=copy.deepcopy(r)
        self.assertEqual(m.audit(a, m.load_receipt(json.dumps(r).encode())), "CONSISTENT OPTOUT_TWO_BOOTS_RECEIPT_ONLY")
        self.assertEqual(r,frozen)

    def test_malformed_json(self):
        for wire in [b'{"a":1,"a":1}',b'{"a":NaN}', b' ', b'\xff', b'[]'*35000, b'['*1100+b']'*1100]:
            with self.subTest(wire=wire[:30]), self.assertRaisesRegex(m.Rejected, "SHAPE"):
                m.load_receipt(wire)

    def test_authentication_must_be_external(self):
        a,r=fixtures()
        for change in [{"nonces":["2"*32,"3"*32]}, {"nonces":["e"*32,"e"*32]}, {"overlay":[17,321]},
                       {"uid":True},{"base":"b"*64},{"subject_due":T-60000},{"sentinel_due":T+120000}]:
            with self.subTest(change=change), self.assertRaises(m.Rejected):
                m.audit(a | change, r)

    def test_changed_evidence_rejected(self):
        a,base=fixtures()
        cases=[
            (".base_after","7"*64),(".extraneous",False),("second_boot.boot","7"*32),
            ("second_boot.nonce","e"*32),("first_boot.poweroff",1),("first_boot.lossless",False),
            ("second_boot.workbench_closed",False),("second_boot.manager_active",False),
            ("second_boot.overlay",[17,321]), ("second_boot.uid",1002), ("second_boot.base","b"*64),
            ("control.start_mono",False),("control.exit_mono",41100),("control.timer_owned",False),
            ("control.trigger_mono",11000), ("control.normal_success",False),
            ("positive.digest","3"*64),("positive.posted_rows",0),("before.posted_entries",1),
            ("control.subject_due",T+60000), ("before.utc",T),("positive.sentinel_paused",True),
            ("optout.actions",["unlink-consent-marker","stop-service","user-disable-now-timer"]),
            ("optout.reconfigure_after_second_boot",True),("optout.drained",False),("optout.success",False),
            ("first_window.origin","manager-start"),("second_window.origin","after-drain"),
            ("first_window.triggers",1),("second_window.activations",1),("second_window.queued_jobs",True),
            ("first_window.consent_absent",False),("second_window.timer_inactive",False),
            ("second_window.timer_disabled",False),("first_window.service_inactive",False),
            ("first_window.last.db",["9"*32,12]),("second_window.last.digest","5"*64),
            ("first_window.first.sentinel_rows",1),("second_window.last.sentinel_entries",1),
            ("second_window.last.schedules",1),("second_window.last.posted_entries",0),
            ("second_window.last.sentinel_due",T+120000),("first_window.last.mono",7000),
            ("second_window.first.utc",T+40000),("second_window.first.sentinel_paused",True)]
        for path,v in cases:
            r=copy.deepcopy(base); nodes=path.strip(".").split("."); obj=r
            for nm in nodes[:-1]: obj=obj[nm]
            obj[nodes[-1]]=v
            with self.subTest(path=path), self.assertRaises(m.Rejected): m.audit(a,r)

    def test_closed_windows_and_clock(self):
        a,b=fixtures()
        for stage,t,mono,message in [("first_window",70000,110000,"DUE_WINDOW"),("second_window",189999,58999,"DUE_WINDOW"),
                                      ("second_window",200000,60300,"CLOCK")]:
            r=copy.deepcopy(b); r[stage]["last"].update(utc=T+t, mono=mono)
            with self.subTest(stage=stage,t=t), self.assertRaisesRegex(m.Rejected,message):
                m.audit(a,r)
        r=copy.deepcopy(b)
        for s in ["first","last"]:
            r["second_window"][s]["mono"]+=200000
        with self.assertRaisesRegex(m.Rejected,"REBOOT"): m.audit(a,r)

    def test_annotations_cannot_stand_in_for_the_evidence(self):
        a,r=fixtures()
        for k in r:
            with self.subTest(k=k), self.assertRaisesRegex(m.Rejected,"SHAPE"):
                m.audit(a,{f:v for f,v in r.items() if f!=k})


if __name__ == "__main__":
    unittest.main()

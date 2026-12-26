"""Check co-painted detail, forbidden contact and reveal tests on the native pixel grid."""
from hashlib import sha256
from itertools import combinations
import json

import cv2
import numpy as np


def plane(rect, rgba):
    x,y,r,b = rect
    if (b-y, r-x) != rgba.shape[:2]:
        raise ValueError("For pair audit supply native unpadded tiles matching rect, without resizing")
    alpha = rgba[:,:,3].copy()
    # Interior dark strokes and light accents. Exclude alpha boundaries and flat fills.
    gray = cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY)
    kernel = np.ones((5,5), np.uint8)
    mask = (alpha >= 160).astype("uint8")
    hi = cv2.dilate(gray*mask, kernel)
    lo = cv2.erode(np.where(mask, gray, 255).astype("uint8"), kernel)
    lines = ((cv2.subtract(hi,gray)>=20)|(cv2.subtract(gray,lo)>=20)) & (mask!=0)
    # RGB quantization alone would flag all shared palette areas as double ink.
    rgb = rgba[:,:,:3] // 8
    code = (rgb[:,:,0].astype(np.uint16)*32 + rgb[:,:,1])*32 + rgb[:,:,2]
    detail = np.where(lines, code+1, 0).astype("uint16")
    return rect, alpha, detail, int((alpha>24).sum())


def window(a, b, shift=(0,0), roi=None):
    x,y,r,t = a[0]
    u,v,w,h = b[0]
    dx,dy = shift
    x,y,r,t = x+dx,y+dy,r+dx,t+dy
    l,top,right,bottom = max(x,u),max(y,v),min(r,w),min(t,h)
    if roi:
        l,top,right,bottom = max(l,roi[0]),max(top,roi[1]),min(right,roi[2]),min(bottom,roi[3])
    if l>=right or top>=bottom:
        return None
    return (np.s_[top-y:bottom-y,l-x:right-x], np.s_[top-v:bottom-v,l-u:right-u], l, top)


def locate(mask, x, y):
    l,t,w,h = cv2.boundingRect(mask.astype("uint8"))
    return [l+x,t+y,l+x+w,t+y+h] if w else None


def measure(a, b):
    box = window(a,b)
    if not box:
        return {"px":0}
    i,j,x,y = box
    both = (a[1][i]>24) & (b[1][j]>24)
    n = int(both.sum())
    if not n:
        return {"px":0}
    p,q = a[2][i],b[2][j]
    same = (p>0) & (p==q)
    details = int(same.sum())
    item = dict(px=n, smaller_fraction=round(n/min(a[3],b[3]),5), matched_detail_px=details,
                intersection=locate(both,x,y))
    if details>=8:
        # A run of matched accents is more useful to the artist than a dispersed count.
        count, labels, stats, _ = cv2.connectedComponentsWithStats(same.astype("uint8"),connectivity=8)
        k = 1+int(np.argmax(stats[1:,4]))
        l,t,w,h,area = map(int,stats[k])
        item.update(largest_run=area, detail_rect=[x+l,y+t,x+l+w,y+t+h])
    return item


def require_rect(r):
    if (not isinstance(r,list) or len(r)!=4 or not all(type(v) is int for v in r)
            or r[0]>=r[2] or r[1]>=r[3]):
        raise ValueError("Use a nonempty native integer [left,top,right,bottom] region")
    return r


def reveal(a, b, rule):
    # Move the top piece virtually. Only formerly opaque pixels inside the intended seam count.
    l,t,r,u = require_rect(rule["region"])
    x,y,right,bottom = a[0]
    if not (x<=l and y<=t and r<=right and u<=bottom):
        raise ValueError("Reveal region must lie within the moving layer rect")
    original = a[1][t-y:u-y,l-x:r-x] >= 160
    dummy = ([l,t,r,u],)
    def crop(src, shift):
        view = np.zeros(original.shape, np.uint8)
        span = window(src, dummy, shift)
        if span:
            view[span[1]]=src[1][span[0]]
        return view
    backing = crop(b, (0,0))>=160
    probes = []
    for shift in rule["offsets"]:
        if len(shift)!=2 or not all(type(v) is int for v in shift) or not any(shift):
            raise ValueError("Offsets must be nonzero integer pixel translations")
        exposed = original & (crop(a,shift)<25)
        gap = exposed & ~backing
        probes.append(dict(offset=shift, exposed_px=int(exposed.sum()), gap_px=int(gap.sum()),
                           gap_rect=locate(gap,l,t)))
    return probes


def check(spec, planes, results):
    policies = {}
    for rule in spec.get("pairs", []):
        a, b = rule["top"], rule["base"]
        key = frozenset([a,b])
        if (a==b or a not in results or b not in results or key in policies
                or rule["relation"] not in ("scan","separate","cover","alternate","reveal")):
            raise ValueError(f"Invalid or duplicate pair: {a}, {b}")
        policies[key] = rule
    contacts, alerts = [], []
    relative = set()
    for row in spec["layers"]:
        for n in row.get("moves_against",[]):
            if n == row["name"] or n not in results:
                raise ValueError(f"Invalid relative motion partner: {n}")
            relative.add(frozenset([row["name"],n]))
    for i,j in combinations(results,2):
        rule = policies.get(frozenset([i,j]),{})
        top,base = rule.get("top",i),rule.get("base",j)
        if top not in planes or base not in planes:
            continue # already blocked as a missing or invalid material
        a,b = planes[top],planes[base]
        item = measure(a,b)
        moving = frozenset([i,j]) in relative
        if not (item["px"] or rule or moving):
            continue
        mode = rule.get("relation","scan")
        item.update(layers=[top,base], relation=mode)
        item["hidden"] = [n for n in (top,base) if results[n].get("hidden")]
        errors, review = [], []
        if moving and mode not in ("separate","alternate","reveal"):
            errors.append("missing_motion_test")
        if rule.get("require_psd_order"):
            if any("stack" not in results[n] for n in (top,base)):
                errors.append("unknown_stack_order")
            elif results[top]["stack"]<=results[base]["stack"]:
                errors.append("reversed_stack")
        if "area_px" in rule:
            lo,hi = rule["area_px"]
            if type(lo) is not int or type(hi) is not int or not 0<=lo<=hi:
                raise ValueError("area_px must be an inclusive [min,max] integer range")
            if not lo<=item["px"]<=hi:
                errors.append("overlap_outside_budget")
        if mode=="separate" and item["px"]:
            errors.append("forbidden_overlap")
        if mode in ("cover","reveal") and not item["px"]:
            errors.append("missing_underpaint")
        if mode=="reveal":
            probes = item["probes"] = reveal(a,b,rule)
            if not any(p["exposed_px"] for p in probes):
                errors.append("unexercised_reveal")
            if any(p["gap_px"] for p in probes):
                errors.append("backing_hole")
        # Full identical paint is an error except for explicitly alternate appearances.
        if (item["px"] and a[0]==b[0] and results[top]["rgba_sha256"]==results[base]["rgba_sha256"]
                and mode!="alternate"):
            errors.append("duplicated_material")
        if item.get("largest_run",0)>=12:
            review.append("coincident_detail")
        if mode=="alternate":
            review.append("verify_mutual_exclusion")
        if review or errors:
            facts = [[n,results[n]["rgba_sha256"],results[n]["rect"],results[n].get("stack")] for n in (top,base)]
            facts.append({k:v for k,v in rule.items() if k not in ("review","top","base","relation")})
            item["evidence"] = sha256(json.dumps([facts,item,review,errors],
                                                 sort_keys=True).encode()).hexdigest()
            ack = rule.get("review",{})
            if review and ack.get("evidence")==item["evidence"] and ack.get("basis","").strip():
                item["reviewed"]=dict(items=review,basis=ack["basis"])
                review=[]
            item.update(errors=errors,review=review)
            if review or errors:
                alerts.append(item)
        contacts.append(item)
    return dict(checked_pairs=len(planes)*(len(planes)-1)//2, contacts=contacts,alerts=alerts)

"""Read-only annual shop statistics. No customer data or unencrypted metrics are output."""
import os, sys, json, time, calendar, datetime as dt, collections, re, base64, zlib, io, csv, zipfile
import requests
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
START="2026-01-01"
END="2026-12-22"
KEY='-----BEGIN PUBLIC KEY-----\nMIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA6ncNxCH8a4OcKlUp/6PQ\nXhlvJ0b4I7Ua/e+0MGevTfuO+nXb+cCTdCJGSBsjwoc44ATlkDe/vDmuRXOciGpR\ngqoq9MbIxoqRRdEHMQVaIGW8Bgg8EUdfyAl9Fd2Mp1EitUqop2pEyfT+r5mumGgI\ngc8IkljQrNdCaNkd2+To2IZ/CukuVXS98qWDp4y2Sem9n0vgrzU0aTBvrP3BC3N7\nKaeJDrdE389YMTWDx6MZ2yif2+IdYrykji/Mg1eqYyazfECIn0KOPFNKyrwSoKZY\n7sRQjtkI3ZfL19VnzJoD8DvoOXFCCihxAPbRWLZtbYdk2BJEsVcXQFQJPczicp9k\nowIDAQAB\n-----END PUBLIC KEY-----\n'
RESULT={"mode":sys.argv[1],"start":START,"end":END,"status":{}}
S=requests.Session()
def req(method,url,headers,**kw):
    for attempt in range(4):
        try:
            r=S.request(method,url,headers=headers,timeout=60,**kw)
        except requests.RequestException:
            if attempt==3: raise RuntimeError("network failure")
            time.sleep(2**attempt);continue
        if r.status_code==429:
            if attempt==3: raise RuntimeError("HTTP 429")
            time.sleep(min(65,max(10,int(r.headers.get("Retry-After","0") or "0") if str(r.headers.get("Retry-After","")).isdigit() else 0,2**attempt)));continue
        if r.status_code>=500:
            if attempt==3: raise RuntimeError("HTTP "+str(r.status_code))
            time.sleep(2**attempt);continue
        if r.status_code>=400: raise RuntimeError("HTTP "+str(r.status_code))
        return r
    raise RuntimeError("retries")
def obj(method,url,headers,**kw):
    r=req(method,url,headers,**kw)
    return r.json() if r.status_code!=204 else None
def task(name,fn):
    try:
        RESULT[name]=fn()
        RESULT["status"][name]="ok"
    except Exception as e:
        RESULT["status"][name]=str(e)[:120] if type(e) is RuntimeError else type(e).__name__
def norm(x): return re.sub(r"[^a-zа-я0-9]","",str(x or "").lower())
def isms(b,n="",sku=""):
    b,n=norm(b),norm(n)
    if "markshmidt" in b or "markshmidt" in n: return True
    if b and ("jrl" in b or "jrl" in n): return False
    return False
def batches():
    for m in range(1,13):
        yield (f"2026-{m:02d}-01", END if m==12 else f"2026-{m:02d}-{calendar.monthrange(2026,m)[1]:02d}")
def no_older(t): return START <= str(t)[:10] <= END
def counter_rows(values): return [[*k, v] if isinstance(k,tuple) else [k,v] for k,v in values.items()]
def oz(path,body):
    return obj("POST","https://api-seller.ozon.ru"+path,{"Client-Id":os.environ["OZON_CLIENT_ID"],"Api-Key":os.environ["OZON_API_KEY"]},json=body)
def ozcatalog():
    ids=[];last=""
    for _ in range(30):
        d=(oz("/v3/product/list",{"filter":{"visibility":"ALL"},"last_id":last,"limit":1000}).get("result") or {})
        rows=d.get("items") or [];ids.extend(str(p["product_id"]) for p in rows)
        nxt=d.get("last_id")
        if not rows or len(rows)<1000 or not nxt or nxt==last:break
        last=nxt
    catalog={}; attrs={}
    try:
        cursor=""
        for _ in range(30):
            d=oz("/v4/product/info/attributes",{"filter":{"visibility":"ALL"},"limit":1000,"last_id":cursor})
            rows=d.get("result") or []
            if isinstance(rows,dict):rows=rows.get("items") or []
            for p in rows:
                brand=""
                for a in p.get("attributes") or []:
                    vs=a.get("values") or []
                    if a.get("id")==85 or norm(a.get("name")) in ("brand","бренд"):
                        brand=" ".join(str(v.get("value") or "") for v in vs)
                attrs[str(p.get("id") or p.get("product_id"))]=[brand,p.get("name") or "",p.get("offer_id") or ""]
            nxt=d.get("last_id")
            if not rows or len(rows)<1000 or not nxt or nxt==cursor:break
            cursor=nxt
    except Exception:
        pass
    for i in range(0,len(ids),500):
        d=oz("/v3/product/info/list",{"product_id":ids[i:i+500]})
        rows=d.get("items") or (d.get("result") or {}).get("items") or []
        for p in rows:
            pid=str(p.get("id") or p.get("product_id"));a=attrs.get(pid,["","",""])
            entry=[p.get("offer_id") or a[2],p.get("name") or a[1],a[0]]
            for sku in [p.get("sku"),p.get("fbo_sku"),p.get("fbs_sku"),*(s.get("sku") for s in p.get("sources") or [])]:
                if sku:catalog[str(sku)]=entry
            if entry[0]:catalog["offer:"+str(entry[0])]=entry
    return catalog
def oanalytics():
    # Year range first; if unavailable fall back to quarterly, retaining exact coverage metadata.
    metrics=["delivered_units","returns"]
    def collect(a,b):
        rows=[];offset=0
        for _ in range(30):
            d=oz("/v1/analytics/data",{"date_from":a,"date_to":b,"metrics":metrics,"dimension":["sku"],"filters":[],"sort":[{"key":"delivered_units","order":"DESC"}],"limit":1000,"offset":offset})
            part=(d.get("result") or {}).get("data") or []
            for r in part:
                dim=(r.get("dimensions") or [{}])[0]; m=r.get("metrics") or []
                if len(m)!=2: raise RuntimeError("unexpected metrics")
                rows.append([str(dim.get("id") or ""),dim.get("name") or "",int(m[0]),int(m[1])])
            if len(part)<1000:return rows
            offset+=1000
        raise RuntimeError("pagination limit")
    try:return {"coverage":[[START,END]],"rows":collect(START,END)}
    except RuntimeError as e:
        return {"error":str(e)}
def ofinan():
    out=[];months={}
    for m in range(1,12):
        try:
            d=oz("/v2/finance/realization",{"year":2026,"month":m})
            rows=(d.get("result") or {}).get("rows") or []
            if not rows: raise RuntimeError("empty")
            for r in rows:
                p=r.get("item") or {}
                sold=int((r.get("delivery_commission") or {}).get("quantity") or 0)
                ret=int((r.get("return_commission") or {}).get("quantity") or 0)
                if sold or ret:out.append([m,str(p.get("offer_id") or p.get("sku") or ""),str(p.get("sku") or ""),p.get("name") or "",sold,ret])
            months[str(m)]="ok"
        except Exception as e:months[str(m)]=str(e)[:80] if type(e) is RuntimeError else type(e).__name__
    return {"months":months,"rows":out}
def opost(scheme):
    sales=collections.Counter();geo=collections.Counter();seen=set();city_missing=0;coverage=[];errors={}
    for a,b in batches():
        off=0;cursor=""
        try:
            for page in range(1000):
                limit=100
                body={"dir":"ASC","filter":{"since":a+"T00:00:00.000Z","to":b+"T23:59:59.999Z","status":"delivered"},"limit":limit,"with":{"analytics_data":True}}
                if scheme=="fbs":
                    if cursor:body["cursor"]=cursor
                else:
                    if cursor:body["cursor"]=cursor
                d=oz("/v4/posting/fbs/list" if scheme=="fbs" else "/v3/posting/fbo/list",body)
                r=d.get("result",d)
                rows=r if isinstance(r,list) else r.get("postings",r.get("items",[]))
                if not rows:break
                prev=len(seen)
                for p in rows:
                    oid=str(p.get("posting_number") or p.get("order_id") or "")
                    if not oid or oid in seen:continue
                    seen.add(oid)
                    if p.get("status") not in ("delivered","DELIVERED"):continue
                    analytics=p.get("analytics_data") or {}
                    city=analytics.get("city") or ""
                    country=analytics.get("country") or ""
                    region=analytics.get("region") or ""
                    for i in p.get("products") or []:
                        sku=str(i.get("offer_id") or i.get("sku") or "")
                        name=i.get("name") or "";qty=int(i.get("quantity") or 0)
                        sales[(sku,name)]+=qty
                        if city:geo[(sku,str(city),str(region),str(country))]+=qty
                        else:city_missing+=qty
                if len(seen)==prev:raise RuntimeError("pagination repeated")
                if isinstance(r,dict):
                    nxt=r.get("cursor") or r.get("next_cursor") or d.get("cursor")
                    hn=r.get("has_next",d.get("has_next",None))
                    if hn is False:break
                    if nxt and nxt!=cursor:cursor=nxt
                    elif len(rows)>=limit:raise RuntimeError("cursor missing")
                    elif len(rows)<limit:break
                elif len(rows)<limit:break
                off+=len(rows)
            else:raise RuntimeError("pagination limit")
            coverage.append(a[:7])
        except Exception as e:errors[a[:7]]=str(e)[:80] if type(e) is RuntimeError else type(e).__name__
    return {"coverage":coverage,"errors":errors,"sales":counter_rows(sales),"geo":counter_rows(geo),"city_missing_all":city_missing}
def oreviews():
    out=collections.Counter();seen=set();last=""
    for _ in range(1000):
        d=oz("/v1/review/list",{"limit":100,"last_id":last,"sort_dir":"DESC","status":"ALL"})
        r=d.get("result",d)
        rows=r if isinstance(r,list) else r.get("reviews",[])
        if not rows:break
        for x in rows:
            date=x.get("published_at") or x.get("created_at")
            rid=x.get("id")
            if rid in seen:continue
            seen.add(rid)
            if no_older(date):out[(str(x.get("sku") or ""),int(x.get("rating") or x.get("grade") or 0))]+=1
        if all(str(x.get("published_at") or x.get("created_at") or "")[:10] < START for x in rows):break
        nxt=d.get("last_id") or (r.get("last_id") if isinstance(r,dict) else "")
        if not nxt or nxt==last or d.get("has_next") is False:break
        last=nxt
    else:raise RuntimeError("pagination limit")
    return counter_rows(out)
def wb(path,method="GET",kind="WB_API_KEY",**kw):
    key=os.environ.get(kind) or os.environ["WB_API_KEY"]
    return obj(method,path,{"Authorization":key},**kw)
def wbfinance():
    out=collections.Counter();catalog={};seen=set();last=0
    fields=["rrdId","nmId","brandName","vendorCode","title","subjectName","sellerOperName","quantity","saleDt"]
    for page in range(30):
        rows=wb("https://finance-api.wildberries.ru/api/finance/v1/sales-reports/detailed","POST","WB_FINANCE_API_KEY",json={"dateFrom":START,"dateTo":END,"period":"weekly","limit":100000,"rrdId":last,"fields":fields})
        if not rows:break
        if not isinstance(rows,list):raise RuntimeError("invalid rows")
        for r in rows:
            op=r.get("sellerOperName");b=r.get("brandName") or r.get("brand") or "";sku=str(r.get("vendorCode") or r.get("sa_name") or "");name=r.get("title") or "";subject=r.get("subjectName") or r.get("subject") or ""
            if not isms(b,name,sku):continue
            qty=int(r.get("quantity") or 0)
            if op in ("Продажа","Возврат"):
                out[(sku,name,subject,op)]+=qty
                catalog[str(r.get("nmId") or "")]=[sku,name,b,subject]
        nxt=int(rows[-1].get("rrdId") or 0)
        if not nxt or nxt==last:raise RuntimeError("pagination missing")
        last=nxt
        if len(rows)<100000:break
        time.sleep(62)
    else:raise RuntimeError("pagination limit")
    return {"rows":counter_rows(out),"catalog":catalog,"page_count":page+1,"period":"weekly reports"}
def wbreviews():
    out=collections.Counter();seen=set();status={}
    urls=[("archive","https://feedbacks-api.wildberries.ru/api/v1/feedbacks/archive",{}),("answered","https://feedbacks-api.wildberries.ru/api/v1/feedbacks",{"isAnswered":"true"}),("unanswered","https://feedbacks-api.wildberries.ru/api/v1/feedbacks",{"isAnswered":"false"})]
    for label,url,extra in urls:
        try:
            for p in range(100):
                params={"take":5000,"skip":5000*p,"order":"dateDesc",**extra}
                d=wb(url,kind="WB_FEEDBACK_API_KEY",params=params)
                rows=(d.get("data") or {}).get("feedbacks") or []
                for x in rows:
                    if x.get("id") in seen:continue
                    seen.add(x.get("id"))
                    if not no_older(x.get("createdDate")):continue
                    i=x.get("productDetails") or {}
                    out[(str(i.get("nmId") or ""),str(i.get("supplierArticle") or ""),str(i.get("brandName") or ""),str(i.get("productName") or ""),int(x.get("productValuation") or 0))]+=1
                if len(rows)<5000 or all(str(x.get("createdDate") or "")[:10] < START for x in rows):break
                time.sleep(.5)
            else:raise RuntimeError("pagination limit")
            status[label]="ok"
        except Exception as e:status[label]=str(e)[:80] if type(e) is RuntimeError else type(e).__name__
    return {"rows":counter_rows(out),"status":status}
def wbgeo():
    # The statistics API covers only its available history (normally 90 days); it returns regions, not cities.
    d=wb("https://statistics-api.wildberries.ru/api/v1/supplier/sales",params={"dateFrom":"2026-09-24","flag":0})
    count=collections.Counter();dates=[]
    for r in d or []:
        if not no_older(r.get("date")):continue
        if not isms(r.get("brand"),r.get("subject"),r.get("supplierArticle")):continue
        if not str(r.get("saleID") or "").startswith("S"):continue
        dates.append(str(r.get("date"))[:10])
        count[(str(r.get("countryName") or ""),str(r.get("oblastOkrugName") or ""),str(r.get("regionName") or ""))]+=1
    return {"earliest":min(dates,default=""),"latest":max(dates,default=""),"regions":counter_rows(count),"api_rows":len(d or [])}
def ya(method,path,**kw):
    return obj(method,"https://api.partner.market.yandex.ru"+path,{"Api-Key":os.environ["YANDEX_MARKET_API_KEY"]},**kw)
def yacamps():
    d=ya("GET","/v2/campaigns");return d.get("campaigns") or (d.get("result") or {}).get("campaigns") or []
def yagets(path,field,body,limit=100):
    tok=""
    for _ in range(1000):
        params={"limit":limit}
        if tok:params["pageToken"]=tok
        d=ya("POST",path,params=params,json=body).get("result") or {}
        rows=d.get(field) or []
        yield from rows
        nxt=(d.get("paging") or {}).get("nextPageToken")
        if not nxt:return
        if nxt==tok:raise RuntimeError("pagination repeated")
        tok=nxt
    raise RuntimeError("pagination limit")
def yacatalog():
    out={}
    ids={str((c.get("business") or {}).get("id") or c.get("businessId") or "") for c in yacamps()}-{""}
    for b in ids:
        for x in yagets(f"/v2/businesses/{b}/offer-mappings","offerMappings",{}):
            offer=x.get("offer") or {}
            out[str(offer.get("offerId") or "")]=[offer.get("name") or "",offer.get("vendor") or ""]
    return out
def yaorders():
    sales=collections.Counter();geo=collections.Counter();seen=set();errors={};coverage=[]
    for c in yacamps():
        cid=c.get("id")
        for a,b in batches():
            try:
                for x in yagets(f"/v2/campaigns/{cid}/stats/orders","orders",{"dateFrom":a,"dateTo":b,"statuses":["DELIVERED","PARTIALLY_DELIVERED","PARTIALLY_RETURNED","RETURNED"]},200):
                    oid=str(x.get("id") or "")
                    if not oid or oid in seen or x.get("fake"):continue
                    seen.add(oid)
                    region=x.get("deliveryRegion") or {}
                    for i in x.get("items") or []:
                        sku=str(i.get("shopSku") or "");name=i.get("offerName") or ""
                        q=int(i.get("count") or 0)
                        rej=sum(int(y.get("itemCount") or 0) for y in i.get("details") or [] if y.get("itemStatus")=="REJECTED")
                        ret=sum(int(y.get("itemCount") or 0) for y in i.get("details") or [] if y.get("itemStatus")=="RETURNED")
                        gross=max(0,q-rej)
                        if x.get("status")=="RETURNED":ret=gross
                        sales[(sku,name,"delivered")]+=gross
                        sales[(sku,name,"returned")]+=min(ret,gross)
                        if gross:geo[(sku,str(region.get("id") or ""),str(region.get("name") or ""))]+=gross
                coverage.append([str(cid),a[:7]])
            except Exception as e:errors[str(cid)+"/"+a[:7]]=str(e)[:80] if type(e) is RuntimeError else type(e).__name__
    return {"coverage":coverage,"errors":errors,"sales":counter_rows(sales),"geo":counter_rows(geo)}
def yareviews():
    out=collections.Counter();ids={str((c.get("business") or {}).get("id") or c.get("businessId") or "") for c in yacamps()}-{""}
    if not ids:raise RuntimeError("business id unavailable")
    coverage=[];errors={};seen=set()
    ranges=[("2025-12-31T23:59:59+03:00","2026-07-01T00:00:00+03:00"),("2026-06-30T23:59:59+03:00","2026-12-23T00:00:00+03:00")]
    # Use distinct 3-month ranges to stay strictly below the six-month limit.
    ranges=[("2025-12-31T23:59:59+03:00","2026-04-01T00:00:00+03:00"),("2026-03-31T23:59:59+03:00","2026-07-01T00:00:00+03:00"),("2026-06-30T23:59:59+03:00","2026-10-01T00:00:00+03:00"),("2026-09-30T23:59:59+03:00","2026-12-23T00:00:00+03:00")]
    for b in ids:
        for a,z in ranges:
            try:
                for x in yagets(f"/v2/businesses/{b}/goods-feedback","feedbacks",{"dateTimeFrom":a,"dateTimeTo":z},50):
                    fid=str(x.get("feedbackId"))
                    if fid in seen:continue
                    seen.add(fid)
                    sku=str((x.get("identifiers") or {}).get("offerId") or "")
                    out[(sku,int((x.get("statistics") or {}).get("rating") or 0))]+=1
                coverage.append([b,a,z])
            except Exception as e:errors[b+"/"+a]=str(e)[:80] if type(e) is RuntimeError else type(e).__name__
    return {"rows":counter_rows(out),"coverage":coverage,"errors":errors}
def yaregions():
    from concurrent.futures import ThreadPoolExecutor
    orders=yaorders()
    ids={row[1] for row in orders["geo"] if row[1]}
    def lookup(rid):
        try:
            d=ya("GET",f"/v2/regions/{rid}");p=d.get("region") or (d.get("regions") or [{}])[0]
            chain=[]
            while p and isinstance(p,dict):
                chain.append([str(p.get("id") or ""),p.get("name") or "",p.get("type") or ""]);p=p.get("parent")
            return [rid,chain]
        except Exception as e:return [rid,[[rid,"",str(e)[:70] if type(e) is RuntimeError else type(e).__name__]]]
    with ThreadPoolExecutor(max_workers=8) as ex:rows=list(ex.map(lookup,sorted(ids)))
    return {"metadata":rows,"orders_coverage":orders["coverage"],"orders_errors":orders["errors"]}
def seal():
    data=zlib.compress(json.dumps(RESULT,ensure_ascii=False,separators=(",",":")).encode(),9)
    aes=os.urandom(32);nonce=os.urandom(12)
    public=serialization.load_pem_public_key(KEY.encode())
    enc=public.encrypt(aes,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))+nonce+AESGCM(aes).encrypt(nonce,data,b"ms2026")
    b64=base64.b64encode(enc).decode()
    for i in range(0,len(b64),2500):print("MS2026ENC:"+str(i//2500)+":"+b64[i:i+2500],flush=True)
    print("MS2026END:"+str((len(b64)+2499)//2500),flush=True)
mode=RESULT["mode"]
if mode=="oz_catalog":task("catalog",ozcatalog)
elif mode=="oz_sales":task("analytics",oanalytics);task("finance",ofinan)
elif mode=="oz_fbo":task("postings",lambda:opost("fbo"))
elif mode=="oz_fbs":task("postings",lambda:opost("fbs"))
elif mode=="oz_reviews":task("reviews",oreviews)
elif mode=="wb_sales":task("finance",wbfinance)
elif mode=="wb_reviews":task("reviews",wbreviews);task("geo",wbgeo)
elif mode=="ya_catalog":task("catalog",yacatalog)
elif mode=="ya_sales":task("orders",yaorders)
elif mode=="ya_reviews":task("reviews",yareviews)
elif mode=="ya_regions":task("regions",yaregions)
seal()

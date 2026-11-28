import json, itertools
hosts = ["192.168.1.10:8000","[::1]:8000","localhost:8000","donnas-pc:8000","homeorch.lan","nas.local","pi.home.arpa",
 "testserver","evil.example.com","rebind.attacker.net:8000","","  Example.LAN:8000  ","homeorch.lan.","localhost.","LOCALHOST",
 "foo.localhost","127.0.0.1","127.1.2.3:80","10.0.0.93:8000","::1","::ffff:127.0.0.1","[::ffff:127.0.0.1]:8000","fe80::1",
 "[fe80::1%eth0]:8000","fe80::1%eth0","2001:db8::1","[2001:db8::1]","[2001:db8::1","0.0.0.0","::","256.1.1.1","01.2.3.4",
 "1.2.3","host.internal","x.localdomain","home.arpa","homearpa","evil.lan.example.com","example.com.local","a:b:c",
 "homeorch.tail1234.ts.net","xn--bcher-kva.example","bücher.lan","İ.lan","sub.HOME","  ","..",".",":8000","[]:80","a..lan",
 "127.0.0.1.","0177.0.0.1","2130706433","[::1]","[::1]extra","1.2.3.4:","1.2.3.4:abc","0:0:0:0:0:0:0:1"]
origins = ["http://192.168.1.10:8000","http://localhost:5173","https://ha.example.com","https://evil.example.com","null","",
 "http://127.0.0.1:8000/","HTTP://LOCALHOST:5173","ftp://localhost","http://","http://[::1]:5173","http://foo.localhost",
 "http://10.0.0.93:8000","http://10.0.0.93:8000/","  http://10.0.0.93:8000  ","http://user@localhost","file://","https://HA.example.com",
 "http://[::ffff:127.0.0.1]","http://127.0.0.1:99999","javascript:alert(1)","https://testserver","http://testserver"]
cors_sets = [[],["*"],["https://ha.example.com"],["https://ha.example.com/","http://x.lan"],["HTTPS://HA.EXAMPLE.COM"]]
extra_sets = [[],["homeorch.example.com"],["Rebind.Attacker.NET:8000"],["evil.example.com."],["[2001:db8::1]:80"]]
out=[]
for h in hosts:
    out.append({"fn":"host_name","args":[h]})
    out.append({"fn":"is_loopback","args":[h]})
    # is_trusted_host stays in Python; its rule is checked through browser_request_error.
    for e in extra_sets: out.append({"fn":"browser_request_error","args":[None,h,[],e,False,None]})
for o in origins:
    for h in ["192.168.1.10:8000","127.0.0.1:8000","10.0.0.93:8000","testserver","Testserver","LOCALHOST:5173",""]:
        for c in cors_sets: out.append({"fn":"origin_allowed","args":[o,h,c]})
fs=[None,"cross-site","same-site","same-origin","none","CROSS-SITE",""]
for o in [None,"http://10.0.0.93:8000","https://evil.example.com","null","http://localhost:5173"]:
    for h in ["10.0.0.93:8000","evil.example.com","homeorch.example.com",""]:
        for tok in [True,False]:
            for f in fs:
                for c,a in [([],[]),(["https://evil.example.com"],["homeorch.example.com"])]:
                    out.append({"fn":"browser_request_error","args":[o,h,c,a,tok,f]})
extra_origins = ["http://[::1","http://a]b","http://[1.2.3.4]","http://x[::1]","http://[::1]x","http://[::1]:5173","http://[vZ.x]","http://[v1.x]",
 "http://[v1.]","http://exa\u2105mple","http://ℂ","http://ｌｏｃａｌｈｏｓｔ:5173","http://u@[::1]","http://u@x[::1]","http://[::1]@evil","http://a\tb",
 "http://local\nhost:5173","\x01http://localhost","http://localhost#frag","http://localhost?q=1","http://localhost/path","1http://x","h+t.p://localhost",
 "http:localhost","//localhost","http://localhost:5173%2f","http://[fe80::1%25eth0]","http://[::1%eth0]","http://\u2100.lan","http://bücher.lan","http://İ.localhost",
 "http://[::ffff:127.0.0.1]:1","http://[0:0:0:0:0:0:0:1]","http://127.0.0.1.","http://localhost.","https://foo.localhost:1/","http://[]",
 "http://[v]","http://[V1.x]","http://ab[cd]","http://:80","http://@","http://localhost\u3000","\u00a0http://localhost\u00a0","http://\x1clocalhost"]
for o in extra_origins:
    for h in ["10.0.0.93:8000","localhost:5173"]:
        out.append({"fn":"origin_allowed","args":[o,h,[]]})
    out.append({"fn":"browser_request_error","args":[o,"10.0.0.93:8000",[],[],False,None]})
for h in ["evil\u0007.com","ev'il.com","ev\"il.com","e'v\"il.com","back\\slash.com","\u200bzw.com","t\u0085ab.com","\u2028x.com","é.com","\U0001F600.com","\U000E0001.com","x\u00ad.com","\ue000.com","\ud7ff.com","\u0378.com","a\u3000b.com","\x1fhost.com\x1c"]:
    out.append({"fn":"browser_request_error","args":[None,h,[],[],False,None]})
    out.append({"fn":"host_name","args":[h]})
print("\n".join(json.dumps(x) for x in out))

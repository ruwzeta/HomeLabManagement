import json, random
random.seed(7)
base=["::1","127.0.0.1","::ffff:127.0.0.1","1:2:3:4:5:6:7:8","1:2:3:4:5:6:7::","::1:2:3:4:5:6:7","1::8","::","fe80::1%eth0","::ffff:7f00:1",
"1:2:3:4:5:6:1.2.3.4","::1.2.3.4","0:0:0:0:0:0:0:1","00000::1","::0001","255.255.255.255","0.0.0.0","1.2.3.04","1.2.3.256","::ffff:127.1.2.3"]
alpha="0123456789abcdefABCDEFg:.%/ "
out=set()
for b in base:
    out.add(b)
    for _ in range(40):
        s=list(b); op=random.random()
        i=random.randrange(len(s)+1)
        if op<0.4: s.insert(i,random.choice(alpha))
        elif op<0.7 and s: s.pop(min(i,len(s)-1))
        elif s: s[min(i,len(s)-1)]=random.choice(alpha)
        out.add("".join(s))
for _ in range(400):
    out.add("".join(random.choice("0123456789abcdef:.") for _ in range(random.randint(1,16))))
for s in sorted(out):
    print(json.dumps({"fn":"is_loopback","args":[s]}))
    print(json.dumps({"fn":"browser_request_error","args":[None,s,[],[],False,None]}))
    print(json.dumps({"fn":"origin_allowed","args":["http://["+s+"]","x",[]]}))

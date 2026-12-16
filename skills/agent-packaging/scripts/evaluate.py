"""Mine aggregate Pi behavior, draft a replay and measure two installations."""
import argparse, collections, json, os, pathlib, re, shutil, subprocess, tempfile, threading, time
P = pathlib.Path
patterns = {
    'investigate': r'\b(find|research|look up|compare|diagnose|search)\b',
    'plan': r'\b(plan|ideas|brainstorm|suggest|alternatives|options)\b',
    'build': r'\b(make|build|create|generate|implement)\b',
    'revise': r'\b(change|instead|actually|replace|swap|remove|undo|cut)\b',
    'check': r'\b(test|check|verify|probability|odds|calculate|validate)\b',
    'save': r'\b(save|remember|record|store|notes)\b',
    'return': r'\b(reopen|resume|continue|previous|last time)\b',
    'external': r'\b(upload|download|publish|sync|fetch|push|pull)\b',
    'export': r'\b(export|serialize|convert)\b',
}
def need(condition, message):
    if not condition:
        raise ValueError(message)

def inspect(paths):
    counts, tools, lengths = collections.Counter(), collections.Counter(), []
    skipped = 0
    for path in sorted(set(P(p).resolve() for p in paths)):
        seen, turns = set(), 0
        with path.open(encoding='utf-8-sig') as stream:
            for raw in stream:
                try:
                    event = json.loads(raw)
                except ValueError:
                    skipped += 1
                    continue
                if event.get('type') == 'compaction':
                    seen.add('compact')
                m = event.get('message', event)
                content = m.get('content', [])
                if m.get('role') == 'user':
                    turns += 1
                    words = content if isinstance(content, str) else ' '.join(x.get('text','') for x in content if x.get('type') == 'text')
                    seen.update(k for k, pattern in patterns.items() if re.search(pattern, words, re.I))
                elif m.get('role') == 'assistant' and isinstance(content, list):
                    for x in content:
                        if x.get('type') == 'toolCall':
                            tools[tool(x.get('name'))] += 1
                elif m.get('role') == 'toolResult' and m.get('isError'):
                    seen.add('recovery')
        if turns:
            lengths.append(turns)
            counts.update(sorted(seen))
    need(lengths, 'No Pi user turns found')
    return dict(sessions=len(lengths), longest=max(lengths), invalid_lines=skipped,
                sessions_with=counts, tools=tools, draft=[
                    dict(id=k, task='', contains=[], source_sessions=n)
                    for k,n in counts.most_common()])

def tool(name):
    return name if name in ('bash','read','write','edit','grep','find','ls') else 'other'

# Only booleans are recorded by the observer. No provider payloads are saved.
observer = r"""
import fs from 'node:fs';
export default function (pi) {
  pi.on('before_provider_request', event => {
    const request = JSON.stringify(event.payload);
    const markers = JSON.parse(fs.readFileSync(process.env.PAIR_INPUT,'utf8'));
    const found = markers.map(m => request.includes(JSON.stringify(m).slice(1,-1)));
    fs.appendFileSync(process.env.PAIR_OUTPUT, JSON.stringify(found)+'\n');
  });
}
"""
def check_step(step, answer, calls, cwd):
    checks = {}
    for i, phrase in enumerate(step.get('contains',[])):
        checks[f'answer{i+1}'] = phrase.casefold() in answer.casefold()
    for i, phrase in enumerate(step.get('excludes',[])):
        checks[f'exclusion{i+1}'] = phrase.casefold() not in answer.casefold()
    for i, phrase in enumerate(step.get('call_contains',[])):
        checks[f'call{i+1}'] = any(phrase in c for c in calls)
    for i, (name, phrases) in enumerate(step.get('files',{}).items()):
        f = (cwd/name).resolve()
        need(f.is_relative_to(cwd), 'Fixture output outside test root')
        checks[f'file{i+1}'] = f.is_file() and all(w in f.read_text(encoding='utf8') for w in phrases)
    return checks

def run_session(root, marker, slash, steps, tmp, pi, timeout, approve):
    source, dest = tmp/'markers',tmp/'proof'
    dest.write_text('')
    p = subprocess.Popen([pi,*(['--approve'] if approve else []),'--mode','rpc','--no-session','-e',str(tmp/'observe.mjs')],
        cwd=root, env=dict(os.environ,PAIR_INPUT=str(source),PAIR_OUTPUT=str(dest)),
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        encoding='utf-8',text=True)
    def send(**msg):
        print(json.dumps(msg),file=p.stdin,flush=True)
    def receive():
        for line in p.stdout:
            try: e=json.loads(line)
            except ValueError: continue
            if e.get('type')=='extension_ui_request':
                send(type='extension_ui_response',id=e['id'],cancelled=True)
            if e.get('type')=='response' and not e.get('success'):
                raise RuntimeError('RPC command failed')
            yield e
        raise RuntimeError('RPC closed or timed out')
    timer = threading.Timer(timeout,p.kill)
    timer.start()
    try:
        send(type='get_state')
        state=next(e['data'] for e in receive() if e.get('type')=='response' and e['command']=='get_state')
        need(not state.get('messageCount'),'Expected a fresh session')
        model=[state['model'].get('provider'),state['model']['id'],state.get('thinkingLevel')]
        rows=[]
        for i,s in enumerate(steps):
            if s.get('compact'):
                send(type='compact')
                next(e for e in receive() if e.get('type')=='response' and e['command']=='compact')
            task=s['task']
            source.write_text(json.dumps([marker,task]),encoding='utf8')
            dest.write_text('')
            start=time.monotonic()
            send(type='prompt',message=f'/{slash} "{task}"' if not i and slash else task)
            calls, names, errors=[],collections.Counter(),0
            for e in receive():
                if e['type']=='tool_execution_start':
                    calls.append(json.dumps(e.get('args',{}),ensure_ascii=False))
                    names[tool(e.get('toolName'))]+=1
                if e['type']=='tool_execution_end':
                    errors+=int(bool(e.get('isError')))
                if e['type']=='agent_end':
                    m=next(x for x in reversed(e['messages']) if x.get('role')=='assistant')
                    need(m.get('stopReason')=='stop','Incomplete model turn')
                    answer=''.join(x['text'] for x in m['content'] if x.get('type')=='text')
                    break
            proof=[json.loads(x) for x in dest.read_text().splitlines()]
            need(proof and proof[0][1] and (i or proof[0][0]),f"Missing task or role proof on step {i+1}, slash={bool(slash)}, first [role, task]={proof[:1]}")
            checks=check_step(s,answer,calls,root)
            rows.append(dict(id=s['id'],model=model,checks=checks,tools=names,errors=errors,
                seconds=round(time.monotonic()-start,2),requests=len(proof),
                with_role=sum(x[0] for x in proof)))
        return rows
    finally:
        timer.cancel()
        p.terminate()
        try: p.wait(5)
        except subprocess.TimeoutExpired: p.kill(); p.wait()
        p.stdin.close()
        p.stdout.close()

def compare(a,b):
    need(a and [x['id'] for x in a]==[x['id'] for x in b],'Unpaired steps')
    diff=[]
    for x,y in zip(a,b):
        need(x['model']==y['model'],'Different model or reasoning settings')
        need(x['checks'] and x['checks'].keys()==y['checks'].keys(),'Unpaired checks')
        for key,v in x['checks'].items():
            w=y['checks'][key]
            if not (v and w):
                diff.append([x['id'],key,'regression' if v else 'baseline failed' if w else 'both failed'])
    return dict(verdict='review' if diff else 'matched tested checks',differences=diff,
                original=a,copy=b)

def replay(args):
    need(args.live,'Explicit --live required for real Pi calls')
    suite=json.loads(P(args.suite).read_text(encoding='utf-8-sig'))
    groups=[]
    ids=set()
    for s in suite['steps']:
        need(s['id'] not in ids and s['task'].strip() and any(s.get(k) for k in
            ('contains','excludes','call_contains','files')),'Each step needs a unique ID, task and checks')
        ids.add(s['id'])
        for k in ('contains','excludes','call_contains'):
            values=s.get(k,[])
            need(isinstance(values,list) and all(isinstance(v,str) and v.strip() for v in values),'Invalid check')
        if not groups or s.get('restart'):
            need(not s.get('compact'),'Cannot compact a new session')
            groups.append([])
        groups[-1].append(s)
    roots=[P(x).resolve(strict=True) for x in (args.original,args.copy)]
    need(not any(x.is_relative_to(y) for x,y in (roots,roots[::-1])),'Use separate roots')
    pi=shutil.which('pi')
    need(pi,'Pi executable required')
    results=[]
    with tempfile.TemporaryDirectory() as directory:
        tmp=P(directory)
        (tmp/'observe.mjs').write_text(observer,encoding='utf8')
        for root,side in zip(roots,['original','copy']):
            config=suite[side]
            marker=config['marker']
            need(len(marker.strip())>=12 and all(marker not in s['task'] for s in suite['steps']),'Use a distinctive role marker')
            results.append([])
            for group in groups:
                results[-1].extend(run_session(root,marker,config.get('slash'),group,tmp,pi,args.timeout,args.approve))
    return compare(*results)

if __name__=='__main__':
    os.umask(0o077)
    cli=argparse.ArgumentParser()
    sub=cli.add_subparsers(dest='command',required=True)
    mine=sub.add_parser('inspect')
    mine.add_argument('paths',nargs='+')
    run=sub.add_parser('replay')
    for key in ('suite','original','copy'):
        run.add_argument(key)
    run.add_argument('--approve',action='store_true',help='Pass --approve only for reviewed test projects')
    run.add_argument('--live',action='store_true')
    run.add_argument('--timeout',type=int,default=1200)
    args=cli.parse_args()
    result=inspect(args.paths) if args.command=='inspect' else replay(args)
    print(json.dumps(result,indent=2))
    if result.get('verdict')=='review':
        raise SystemExit(1)

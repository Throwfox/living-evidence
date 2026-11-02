"""Project-scoped terminology catalog and optimistic, audited edits.

The project catalog is an overlay over the installed vocabulary. Missing definitions
are preserved as unknown, never inferred from a claim label.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from threading import RLock
from datetime import datetime, timezone
from living_evidence.tools.normalize.vocab import Vocab, VOCAB_ROOT

FIELDS = {'population': 'populations', 'intervention': 'interventions',
          'comparator': 'comparators', 'outcome': 'outcomes'}
DIMENSIONS = (*FIELDS.values(), 'data_sources', 'confounders')
LOCK = RLock()

def read(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default

def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')
    tmp.replace(path)

def revision(store):
    h=hashlib.sha256()
    paths=[store/'state.json', store/'_audit/terminology.json', *sorted((store/'claims').glob('c_*.json')),
           *sorted((store/'reviews').glob('*.json'))]
    for p in paths:
        if p.exists(): h.update(str(p.relative_to(store)).encode()); h.update(p.read_bytes())
    # A local vocabulary change must also invalidate open editor pages.
    for dim in DIMENSIONS:
        v=Vocab.load(dim)
        h.update(json.dumps({k:e.model_dump() for k,e in v.entries.items()},sort_keys=True).encode())
    return h.hexdigest()

def catalog(store, vocab_root=None):
    saved=read(store/'_audit/terminology.json', {'entries':{},'history':[], 'decisions':{}})
    entries={}
    for dim in DIMENSIONS:
        for code,e in Vocab.load(dim, root=vocab_root).entries.items():
            entries[dim+':'+code]={**e.model_dump(), 'dimension':dim,'origin':'installed vocabulary'}
    entries.update(saved.get('entries',{}))
    uses=[]
    for p in sorted((store/'claims').glob('c_*.json')):
        c=read(p)
        for field,dim in FIELDS.items():
            facet=c.get(field) or {}; code=facet.get('code')
            if not code:
                if facet:
                    uses.append({'claim_id':c['claim_id'],'study_id':c['study_id'],'field':field,
                                 'dimension':dim,'code':None,'expression':facet.get('label',''),
                                 'quote':facet.get('quote',''),'key':None})
                continue
            key=dim+':'+code
            if key not in entries:
                entries[key]={'dimension':dim,'code':code,'label':code,'definition':None,
                              'status':'unknown','synonyms':[], 'origin':'claim reference; definition unavailable'}
            uses.append({'claim_id':c['claim_id'],'study_id':c['study_id'],'field':field,
                         'dimension':dim,'code':code,'expression':facet.get('label',''),'quote':facet.get('quote',''), 'key':key})
        for field,code in (c.get('codes') or {}).items():
            if field == 'rwe.data_source_name':
                dim='data_sources';expression=(c.get('rwe') or {}).get('data_source_name','')
            elif field.startswith('rwe.confounders/'):
                dim='confounders';expression=field.split('/',1)[1]
            else:
                continue
            key=dim+':'+code
            if key not in entries:
                entries[key]={'dimension':dim,'code':code,'label':code,'definition':None,
                    'status':'unknown','synonyms':[], 'origin':'claim reference; definition unavailable'}
            uses.append({'claim_id':c['claim_id'],'study_id':c['study_id'],'field':field,
                         'dimension':dim,'code':code,'expression':expression,'quote':'','key':key})
    return {'revision':revision(store),'entries':entries,'uses':uses,
            'history':saved.get('history',[]),'decisions':saved.get('decisions',{}),
            'scope':'PICO, data-source and confounder vocabularies and saved code mappings; project-local edits; installed vocabulary is unchanged.'}

def apply(store, body):
    with LOCK:
        data=catalog(store)
        if body.get('revision') != data['revision']:
            raise ValueError('Project or vocabulary changed. Reload before saving; your draft has not been applied.')
        action=body.get('action'); before={}; after={}; writes={}
        saved=read(store/'_audit/terminology.json',{'entries':{},'history':[],'decisions':{}})
        saved.setdefault('decisions',{})
        key=body.get('key'); entry=data['entries'].get(key)
        if action in {'rename','validate','merge'}:
            if not entry or entry.get('merged_into'): raise ValueError('Select an active vocabulary entry.')
            affected=[u for u in data['uses'] if u['key']==key]
            before={key:entry}; edited=dict(entry)
            if action=='rename':
                label=str(body.get('label','')).strip()
                if not label: raise ValueError('A display name is required.')
                edited['label']=label
            elif action=='validate':
                if not entry.get('definition'): raise ValueError('A concept definition is required before validation.')
                edited['status']='validated'
            else:
                target=data['entries'].get(body.get('target'))
                if not target or target.get('merged_into') or target['dimension']!=entry['dimension'] or target['code']==entry['code']:
                    raise ValueError('Choose a different active concept in the same dimension.')
                edited['merged_into']=target['code']
                target=dict(target)
                target['synonyms']=list(dict.fromkeys([*target.get('synonyms',[]),entry['label'],*entry.get('synonyms',[])]))
                saved['entries'][body['target']]=target
                for u in affected:
                    p=store/'claims'/f"{u['claim_id']}.json"
                    c=writes.get(p) or read(p)
                    if u['field'] in FIELDS:
                        c[u['field']]['code']=target['code']
                    else:
                        c['codes'][u['field']]=target['code']
                    # Mapping changes invalidate the completion fingerprint. Proposal
                    # refs remain until the proposal-review workflow reconciles them.
                    writes[p]=c
                # Remap project-reviewed assignments too, retaining their status.
                for d in saved['decisions'].values():
                    if d.get('code')==entry['code'] and d.get('dimension')==entry['dimension']:
                        d['code']=target['code']
            saved['entries'][key]=edited;after={key:edited}
        elif action=='mapping':
            field=body.get('field');cid=body.get('claim_id')
            if field not in FIELDS or not isinstance(cid,str) or '/' in cid or '\\' in cid:
                raise ValueError('Invalid claim or field.')
            p=store/'claims'/f'{cid}.json'
            if not p.exists(): raise ValueError('Claim not found.')
            c=read(p); facet=c.get(field)
            if not isinstance(facet,dict): raise ValueError('This field is missing; correct the extraction first.')
            status=body.get('status')
            if status not in {'confirmed','uncertain','changed'}:raise ValueError('Invalid mapping decision.')
            if status=='confirmed' and not facet.get('code'):raise ValueError('An uncoded field cannot be confirmed. Choose a term or leave it uncertain.')
            before={field:dict(facet)}
            if status=='changed':
                target=data['entries'].get(body.get('target'))
                if not target or target.get('merged_into') or target['dimension']!=FIELDS[field]:raise ValueError('Choose an active concept in this field dimension.')
                facet['code']=target['code'];writes[p]=c
            after={field:dict(facet)}
            saved['decisions'][cid+':'+field]={'status':status,'code':facet.get('code'),
                'dimension':FIELDS[field],'content_key':c.get('content_key'),'expression':facet.get('label'), 'note':body.get('note','')}
        else:raise ValueError('Unknown action.')
        reason=str(body.get('reason') or body.get('note') or '').strip()
        if action in {'rename','validate','merge'} and not reason:raise ValueError('Record a reason for the shared terminology change.')
        saved['history'].append({'at':datetime.now(timezone.utc).isoformat(),'action':action,
             'base_revision':data['revision'],'before':before,'after':after,'reason':reason,
             'claim_id':body.get('claim_id'),'field':body.get('field'), 'decision':body.get('status'),
             'affected_uses':[u for u in data['uses'] if u['key']==key] if entry else []})
        # Freeze visible definitions on first edit, so exports are project-bound.
        saved['entries']={**data['entries'],**saved['entries']}
        writes[store/'_audit/terminology.json']=saved
        backups={p:p.read_bytes() if p.exists() else None for p in writes}
        try:
            for p,v in writes.items():atomic(p,v)
        except Exception:
            for p,raw in backups.items():
                if raw is None:p.unlink(missing_ok=True)
                else:p.write_bytes(raw)
            raise
        return {'saved':True,'revision':revision(store),'message':'Saved to this project. Terminology changes do not automatically clear normalization tasks; rerun Normalize when mappings change.'}

def effective_vocab_root(store):
    """Materialize project-local definitions for the existing Normalize runner."""
    if not (store/'_audit/terminology.json').exists():return None
    from living_evidence.tools.normalize.governance import DIMENSIONS
    from living_evidence.tools.normalize.vocab import VocabEntry
    d=catalog(store);root=store/'_audit/project-vocabulary'
    for dim in DIMENSIONS:
        rows={code:e.model_dump() for code,e in Vocab.load(dim).entries.items()}
        for e in d['entries'].values():
            if e['dimension']!=dim:continue
            if e.get('merged_into'):
                rows.pop(e['code'],None)
            elif e.get('status')!='unknown':
                rows[e['code']]=VocabEntry(**e).model_dump()
        atomic(root/f'{dim}.json',list(rows.values()))
    return root

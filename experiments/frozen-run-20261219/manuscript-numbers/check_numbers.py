import json,re,sys
N=json.load(open('numbers.json')); s=open(sys.argv[1]).read()
st=N['status']; f=lambda n:f"{n:,}"
need={
 'findings':f(N['findings']), 'verified':f(st['verified']), 'share':f"{N['verified_share']}%", 'flagged':str(st['mismatch']+st['unsupported']),
 'mismatch':f"{st['mismatch']} as mismatches", 'unsupported':f"{st['unsupported']} as unsupported", 'disagreed':f"{N['checkers_disagreed']} findings",
 'dis_pct':f"({100*N['checkers_disagreed']/N['findings']:.1f}%)", 'total':f"US${N['cost']['total']:.2f}", 'per_paper':f"US${N['cost']['per_paper']:.2f}",
 'per_finding':f"US${N['cost']['per_finding']:.3f}", 'hours':f"{N['hours']['total']} hours", 'chunks':f"{N['chunks']} text segments",
 'rows':f(N['fig_rows_kept']), 'imgs':f"{N['fig_images_all']} images", 'img_read':f"{N['fig_images_read']} images", 'img_st':f"{N['fig_studies_with_text']} articles", 'img_studies':f"{N['fig_studies_read']} articles",
 'median':f"median of {int(N['findings_per_study']['median'])} per paper", 'iqr':f"{int(N['findings_per_study']['q1'])}-{int(N['findings_per_study']['q3'])}", 'range':f"{N['findings_per_study']['min']}-{N['findings_per_study']['max']}",
 'hr':f(N['measure']['HR']), 'ci':f(N['with_ci']), 'scope':f(N['relevance']['protocol_specific']), 'xml':f"{N['format']['.xml']} from PubMed Central",
 'cohort':f"{N['design_extracted']['cohort']} were classified as cohort", 'recent':f"{N['published_2024_2026']} (",
}
bad=[k for k,v in need.items() if v not in s]
print('missing:',bad if bad else 'none'); 
for k in bad: print('  ',k,'->',need[k])

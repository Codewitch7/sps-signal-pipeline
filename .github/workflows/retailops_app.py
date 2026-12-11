"""RetailScale: local draft preview and published token access."""
import os, re, json, uuid, html
from urllib.parse import urlparse
import streamlit as st
from io import BytesIO
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from xml.sax.saxutils import escape
import config
from db import Warehouse

st.set_page_config(page_title='RetailScale',page_icon='📈',layout='wide')
PREVIEW=os.getenv('RETAILOPS_LOCAL_PREVIEW')=='1'
st.markdown('''<style>
.stApp {background:#f5f7fb;color:#17243b} [data-testid="stHeader"]{background:#f5f7fb} .block-container{max-width:1180px;padding-top:2rem} [data-testid="stMetric"]{background:white;border:1px solid #dce4ef;border-radius:14px;padding:18px} [data-testid="stMetricValue"]{color:#174eb5} .brand{font-size:24px;font-weight:800;color:#174eb5} .hero{background:#142b52;color:white;border-radius:18px;padding:28px;margin:12px 0 22px} .hero h1{color:white;margin:0;font-size:32px} .hero p{color:#dbe7fa;margin:8px 0} .retailer{background:white;border:1px solid #dce4ef;border-radius:12px;padding:18px;text-align:center;font-weight:700;color:#17243b} .retailer img{display:block;margin:0 auto 10px;width:32px;height:32px} </style>''',unsafe_allow_html=True)
def query(sql,args=()):
    w=Warehouse(config.database_url())
    try:return w.query(sql,args)
    finally:w.close()
def event(kind,metadata=None):
    if PREVIEW:return False
    key=f'{r["id"]}:{kind}'
    if st.session_state.get(key):return True
    eid=st.session_state.setdefault(key+':uuid',str(uuid.uuid4()))
    query('''WITH e AS (INSERT INTO sps.engagement_events(company_id,report_id,channel,event_type,external_event_id,metadata) SELECT company_id,id,'web',%s,%s,%s::jsonb FROM sps.intelligence_reports WHERE id=%s AND status='published' ON CONFLICT(external_event_id) DO NOTHING RETURNING report_id) UPDATE sps.intelligence_reports SET view_count=view_count+CASE WHEN %s='report_view' THEN 1 ELSE 0 END,first_viewed_at=CASE WHEN %s='report_view' THEN COALESCE(first_viewed_at,NOW()) ELSE first_viewed_at END,last_viewed_at=CASE WHEN %s='report_view' THEN NOW() ELSE last_viewed_at END WHERE id IN (SELECT report_id FROM e) RETURNING id''',(kind,eid,json.dumps(metadata or {}),r['id'],kind,kind,kind))
    st.session_state[key]=True
    return True
base='''SELECT r.id,r.company_id,r.report_type,r.sources,r.company_intelligence,r.booking_url,c."Company Name" AS company_name FROM sps.intelligence_reports r JOIN sps.companies c ON c.id=r.company_id'''
try:
    if PREVIEW:
        rows=query(base+" WHERE r.status IN ('draft','approved','published') ORDER BY r.id")
        if not rows:st.stop()
        r=rows[st.sidebar.selectbox('Local preview',range(len(rows)),format_func=lambda i:rows[i]['company_name'])]
    else:
        token=st.query_params.get('token','')
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):st.info('Open your personalized link.');st.stop()
        rows=query(base+" WHERE r.report_token=%s AND r.status='published'",(token,))
        if not rows:st.info('This experience is unavailable.');st.stop()
        r=rows[0]
        event('report_view', {'cta_variant':r['report_type']})
    signals=query('SELECT signal_type,retailer,source_url FROM sps.signals WHERE company_id=%s AND confidence>=0.5 ORDER BY signal_date DESC',(r['company_id'],))
except Exception:
    st.error('Unable to load RetailScale. Check database configuration.');st.stop()
name=r['company_name']; key=str(r['id'])
retailers=list(dict.fromkeys(x.strip() for s in signals for x in re.split(r'[,;]',s['retailer'] or '') if x.strip() and x.strip().lower() not in ('not specified','unknown','n/a','none')))
labels={'edi_hiring':'EDI hiring','retail_partnership':'Retail partnership','retail_expansion':'Retail expansion'}
st.markdown('<div class="brand">▤ RetailScale</div>',unsafe_allow_html=True)
if PREVIEW:st.caption('LOCAL PREVIEW · No engagement data saved')
st.markdown(f'<div class="hero"><p>RETAIL GROWTH &amp; INTEGRATION SIMULATOR</p><h1>{html.escape(name)}</h1><p>Model your next stage of retail growth. Compare operational capacity, staffing and automation scenarios.</p></div>',unsafe_allow_html=True)
if retailers:
    st.subheader('Retailers referenced in your growth signals')
    domains={'walmart':'walmart.com','target':'target.com','kroger':'kroger.com','the vitamin shoppe':'vitaminshoppe.com','vitamin shoppe':'vitaminshoppe.com'}
    for start in range(0,len(retailers),4):
        for col,n in zip(st.columns(4),retailers[start:start+4]):
            domain=domains.get(n.lower()); img=f'<img alt="" src="https://www.google.com/s2/favicons?domain={domain}&sz=64">' if domain else ''
            col.markdown(f'<div class="retailer">{img}{html.escape(n)}</div>',unsafe_allow_html=True)
    st.caption('Public signal references, not independently verified active trading relationships.')
st.write('**Public business context:** '+' · '.join(dict.fromkeys(labels.get(s['signal_type'],s['signal_type']) for s in signals)))
intel=r['company_intelligence'] or {}; text=json.dumps(intel)
tech=[x for x in ['NetSuite','BigQuery','X12','SAP','Microsoft Dynamics'] if re.search(r'\b'+re.escape(x)+r'\b',text,re.I)]
if tech:st.caption('Technology referenced in research: '+ ' · '.join(tech)+' (not verified current deployment)')
mode=r['report_type']
if PREVIEW:
    mode=st.sidebar.selectbox('Module preview', ['edi_hiring','retail_partnership','retail_expansion'],index=['edi_hiring','retail_partnership','retail_expansion'].index(mode),key=key+'previewmode')
key+=mode
cta={'edi_hiring':'Book a complimentary consultation','retail_partnership':'Request a free integration consultation','retail_expansion':'Schedule a complimentary strategy session'}[mode]
headline={'edi_hiring':'Hire vs. automate','retail_partnership':'Retailer launch planner','retail_expansion':'Expansion stress test'}[mode]
st.header(headline)
st.caption('Illustrative starting values. Adjust to your actual operations; no inputs are inferred from company research.')
inputs={}; results={}; notes=[]; bars={}
left,right=st.columns([1,1.25],gap='large')
with left:
    st.subheader('Your assumptions')
    def number(label,value,minimum=0,maximum=100000000):
        v=st.number_input(label,min_value=minimum,max_value=maximum,value=value,key=key+label); inputs[label]=v; return v
    def slider(label,value,maximum=100):
        v=st.slider(label,0,maximum,value,key=key+label); inputs[label]=v; return v
    if mode=='edi_hiring':
        volume=number('Monthly EDI transactions',5000,1); growth=slider('Expected transaction growth (%)',25,200); manual=slider('Manual handling (%)',20); minutes=number('Minutes per manual transaction',5,1,120); rate=number('Loaded hourly labor cost (USD)',35); auto=slider('Manual workload potentially automated (%)',50); cost=number('Annual automation cost estimate (USD; optional)',0)
        current=volume*manual/100*minutes/60; future=current*(1+growth/100); after=future*(1-auto/100)
        results={'Current workload / month':f'{current:,.0f} hrs','Growth workload / month':f'{future:,.0f} hrs','Potential hours released / month':f'{future-after:,.0f}','Gross annual capacity value':f'${(future-after)*rate*12:,.0f}','Additional capacity without automation':f'{(future-current)/160:.2f} FTE','Capacity needed with automation':f'{after/160:.2f} FTE'}
        if cost: results['Capacity value less assumed automation cost']=f'${(future-after)*rate*12-cost:,.0f}'
        bars={'Current workload':current,'Growth without automation':future,'Growth with automation':after}
        notes=['Assumes constant handling rates and 160 hours per FTE per month. Capacity value is not cash savings or SPS pricing.','Explore managed EDI, exception handling and automated document exchange.']
    elif mode=='retail_partnership':
        new=number('Trading partners to onboard',1,1,1000); hours=number('Estimated effort per partner (hours)',40,1,10000); weekly=number('Available team hours per week',20,1,10000)
        steps=['Confirm partner specifications','Prepare item and customer master data','Map required documents','Configure ERP connectivity','Complete testing and applicable certification','Prepare go-live monitoring']
        done=[st.checkbox(x,key=key+x) for x in steps]; inputs['Readiness checklist']={x:y for x,y in zip(steps,done)}
        results={'Checklist completion':f'{sum(done)}/{len(steps)}','Estimated total onboarding effort':f'{new*hours:,.0f} hrs','Estimated effort duration':f'{new*hours/weekly:.1f} weeks','Open readiness tasks':str(len(steps)-sum(done))}
        notes=['Effort duration excludes external approvals, dependencies and waiting time. Checklist is illustrative, not official retailer requirements.','Next steps: '+('; '.join(x for x,y in zip(steps,done) if not y) or 'Validate readiness with your trading partner.'),'Explore trading partner onboarding, compliance support and ERP connectivity.']
    else:
        partners=number('Current trading partners',4,1,10000); new=number('Additional trading partners',3,0,10000); volume=number('Current monthly transactions',5000,1); growth=slider('Existing partner volume growth (%)',20,200); capacity=number('Current monthly transaction capacity',10000,1)
        future=round(volume*(1+growth/100+new/partners)); results={'Projected trading partners':str(partners+new),'Projected monthly transactions':f'{future:,}','Projected capacity utilization':f'{future/capacity*100:.0f}%','Additional capacity required':f'{max(0,future-capacity):,} transactions'}; bars={'Current transactions':volume,'Projected transactions':future,'Declared capacity':capacity}
        notes=['Assumes new partners match average current partner volume. Capacity is user-defined, not a verified system limit.','Explore scalable trading partner connectivity and centralized integration management.']
with right:
    st.subheader('Your projected operational impact')
    for i,(label,value) in enumerate(results.items()):
        if i%2==0: cols=st.columns(2)
        cols[i%2].metric(label,value)
    if bars:
        st.subheader('Compare your options')
        for label,value in bars.items():
            st.write(f'{label}: **{value:,.0f}**'); st.progress(min(1.0,value/max(1,*bars.values())))
    elif mode=='retail_partnership':
        st.subheader('Launch roadmap'); st.progress(sum(done)/len(steps)); st.write('Prepare → Integrate → Validate → Launch')
    for note in notes: st.caption(note)
    st.write('**Where SPS Commerce may fit:** '+notes[-1])
st.divider()
st.header('Chargeback & order processing exposure')
st.caption('Optional scenario assessment. Enter your own estimates; these are not verified company figures or predicted SPS savings.')
if st.checkbox('Include operational risk assessment',key=key+'risk_enabled'):
    a,b=st.columns(2)
    with a:
        orders=st.number_input('Monthly retail orders',min_value=0,value=0,step=100,key=key+'risk_orders')
        incidents=st.number_input('Monthly orders with processing exceptions',min_value=0,max_value=orders,value=0,key=key+'risk_incidents')
        chargebacks=st.number_input('Monthly chargeback incidents',min_value=0,value=0,key=key+'risk_cb')
    with b:
        avg=st.number_input('Average chargeback amount (USD)',min_value=0.0,value=0.0,key=key+'risk_avg')
        handling=st.number_input('Minutes to resolve each order exception',min_value=0,value=0,key=key+'risk_minutes')
        labor=st.number_input('Hourly resolution labor cost (USD)',min_value=0.0,value=0.0,key=key+'risk_labor')
    hours=incidents*handling/60
    exposure=chargebacks*avg
    risk_results={'Monthly chargeback exposure':f'${exposure:,.2f}','Annualized chargeback exposure':f'${exposure*12:,.2f}','Monthly exception resolution workload':f'{hours:,.1f} hrs','Monthly exception labor cost':f'${hours*labor:,.2f}','Order exception rate':f'{incidents/orders*100:.1f}%' if orders else 'Not available'}
    for j,(label,value) in enumerate(risk_results.items()):
        if j%2==0: risk_cols=st.columns(2)
        risk_cols[j%2].metric(label,value)
    inputs.update({'Monthly retail orders':orders,'Monthly order exceptions':incidents,'Monthly chargeback incidents':chargebacks,'Average chargeback (USD)':avg,'Minutes per exception':handling,'Exception labor cost per hour (USD)':labor})
    results.update(risk_results)
    checks=['Retailer document and compliance requirements','Order and inventory data accuracy','Exception monitoring and resolution','Trading partner onboarding and testing']
    st.subheader('Potential bottlenecks to review')
    gaps=[x for x in checks if not st.checkbox(x+' reviewed',key=key+'risk_'+x)]
    inputs['Operational risk review']={x:x not in gaps for x in checks}
    if gaps: st.write('Areas to review: '+ '; '.join(gaps))
    notes.extend(['Chargeback exposure is based on entered incident counts and amounts; annualization assumes a constant monthly rate. Labor cost is separate and may overlap other workload estimates. No savings or chargeback prevention is guaranteed.','Operational review items are self-reported, not a compliance audit. Open items: '+('; '.join(gaps) or 'None marked open.')])
scenario={'module':mode,'cta_variant':cta,'inputs':inputs,'results':results}
def make_pdf():
    buf=BytesIO(); styles=getSampleStyleSheet(); story=[]
    def para(t,style='BodyText'): story.append(Paragraph(escape(str(t)),styles[style])); story.append(Spacer(1,8))
    para('RetailScale | Retail Growth & Integration Simulator','Title'); para(name,'Heading1'); para(headline,'Heading2'); para('Retailers referenced in public information: '+(', '.join(retailers) or 'None identified')+'. Relationships are not independently verified.')
    para('Scenario results','Heading2')
    for k,v in results.items(): para(f'{k}: {v}')
    if bars:
        for k,v in bars.items():
            para(f'{k}: {v:,.0f}'); width=max(1,360*v/max(1,*bars.values())); t=Table([['','']],colWidths=[width,max(1,360-width)],rowHeights=[9]); t.setStyle(TableStyle([('BACKGROUND',(0,0),(0,0),colors.HexColor('#174eb5')),('BACKGROUND',(1,0),(1,0),colors.HexColor('#e5eaf2'))])); story.append(t)
    para('Your assumptions','Heading2')
    for k,v in inputs.items():
        if isinstance(v,dict):
            for a,b in v.items(): para(f'{a}: {"Complete" if b else "Open"}')
        else: para(f'{k}: {v}')
    para('Methodology and next steps','Heading2')
    for note in notes: para(note)
    para(cta,'Heading2'); para('Discuss your integration requirements with an SPS Commerce specialist. This is an independent demonstration; no live booking is configured.')
    SimpleDocTemplate(buf,title='RetailScale - '+name).build(story); return buf.getvalue()
def track_download():
    try: event('pdf_download',{'cta_variant':cta,'module':mode})
    except Exception: pass
st.download_button('Download your personalized report (PDF)',make_pdf(),file_name='RetailScale_'+re.sub(r'[^A-Za-z0-9_-]','_',name)+'.pdf',mime='application/pdf',on_click=track_download)
st.divider(); st.subheader('Explore your integration options'); st.write('Get personalized guidance on your trading partner requirements and automation opportunities.')
consent=st.checkbox('I agree to share this scenario and consultation interest with the sales team.',key=key+'consent')
if st.button(cta,type='primary',disabled=not consent,key=key+'cta'):
    try:
        event('cta_click',{'cta_variant':cta,'module':mode})
        if event('integration_review_requested',scenario): st.success('Your consultation interest has been recorded. No appointment has been booked.')
        else: st.info('Preview only: no data was sent and no appointment was booked.')
    except Exception: st.error('Unable to save your request. Please try again.')
st.caption('Independent demonstration, not an official SPS Commerce service. Live scheduling is not connected.')

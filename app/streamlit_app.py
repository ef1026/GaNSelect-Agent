"""两页共用的工作台导航。"""
import streamlit as st
from ui_components import illustration

st.set_page_config(layout='wide')
select = st.Page('views/smart_select.py', title='智能选型', icon=':material/manage_search:', default=True)
compare = st.Page('views/device_compare.py', title='器件对比', icon=':material/compare_arrows:')
page = st.navigation([select, compare], position='hidden')
with st.sidebar:
    st.html(f'<div class="brand">{illustration("brand.svg")}GaNSelect</div>')
    for item in (select, compare):
        with st.container(key='current' if page.url_path == item.url_path else 'other'):
            st.page_link(item)
    st.html('''<div class="library"><strong>资料范围</strong>
        <div>GaN <span>Infineon · ROHM</span></div>
        <div>SiC <span>Infineon</span></div></div>''')
page.run()

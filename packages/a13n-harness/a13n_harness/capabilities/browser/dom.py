"""Shared DOM predicates for frame-bound browser commands."""

INERT = """element=>{
    for(let n=element;n;n=n.parentElement||n.getRootNode()?.host){if(n.inert)return true;}
    return false;
}"""

FOCUSED = """element=>{
    let active=element.getRootNode().activeElement;
    if(active!==element)return false;
    // Walk outward through hosts, including closed shadow roots on a resolved node.
    for(let root=element.getRootNode();root.host;root=root.host.getRootNode()){
        if(root.host.getRootNode().activeElement!==root.host)return false;
    }
    return !active.shadowRoot?.activeElement;
}"""

EDITABLE = """element=>!element.readOnly&&(element.isContentEditable||element.tagName==='TEXTAREA'||
    element.tagName==='INPUT'&&['text','search','tel','url','email','password','number'].includes(element.type))"""

CHECKED = """element=>{
    if(element.tagName==='INPUT'&&['checkbox','radio'].includes(element.type)){
        return element.type==='checkbox'&&element.indeterminate?'mixed':element.checked;
    }
    const role=element.getAttribute('role')?.trim().split(/\\s+/,1)[0];
    const value=element.getAttribute('aria-checked');
    return ['checkbox','menuitemcheckbox','menuitemradio','option','radio','switch','treeitem'].includes(role)&&
        ['true','false','mixed'].includes(value)?value:null;
}"""

SCROLL_INTO_VIEW = """function(block){this.scrollIntoView({block,inline:block,behavior:'instant'});}"""

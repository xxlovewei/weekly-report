<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, credentialApi } from './api'

const props=defineProps<{ section:string; can:(key:string)=>boolean; root:boolean; account:number }>()
const emit=defineEmits<{refresh:[]}>()
type Row=Record<string,any>
const section=props.section
const titles:Record<string,string>={users:'用户',departments:'部门',roles:'角色',menus:'菜单',permissions:'权限'}
const scopes:Record<string,string>={self:'仅本人',dept:'本部门',tree:'本部门及下级',selected:'指定部门',all:'全部数据'}
const data=ref<Record<string,Row[]>>({})
const search=ref(''), dep=ref(''), role=ref(''), state=ref(''), message=ref(''), busy=ref(false)
const editing=ref<Row|null>(null), original=ref<Row|null>(null), logs=ref(false)
const can=(op:string)=>props.can(section+':'+op)
const name=(key:string,id:string)=>data.value[key]?.find(x=>x.code===id)?.name||id
function tree(key:string,parent:string|null=null,level=0):Row[]{
  return (data.value[key]||[]).filter(x=>x.parent===parent).flatMap(x=>[{...x,level},...tree(key,x.code,level+1)])
}
const departments=computed(()=>tree('departments'))
const rows=computed(()=>{
  const list=['menus','departments'].includes(section)?tree(section):data.value[section]||[]
  return list.filter(x=>(!dep.value||x.department===dep.value)&&(!role.value||x.roles.includes(role.value))&&
    (!state.value||state.value===(!x.is_active?'停用':x.status))&&[x.name,x.code,x.username,x.display_name].join(' ').toLowerCase().includes(search.value.trim().toLowerCase()))
})
async function load(){
  try{
    const result=await api<Record<string,Row[]>>('/system/'+section)
    if(section==='users') result.users=await api<Row[]>('/users')
    data.value=result
  }catch(e){message.value=(e as Error).message}
}
onMounted(load)
function edit(x?:Row,copy=false){
  original.value=x&&!copy?x:null
  editing.value=JSON.parse(JSON.stringify({name:'',code:'',enabled:true,position:0,parent:null,page:null,leader:null,
    scope:'self',permissions:[],departments:[],note:'',username:'',display_name:'',roles:['user'],department:'beijing',
    business_member:true,is_active:true,status:'正常',...x,...(copy?{code:'',name:x?.name+'副本',builtin:false,shared_reports:false}:{})}))
  message.value=''
}
async function run(fn:()=>Promise<unknown>){
  if(busy.value)return
  busy.value=true
  try{await fn(); editing.value=null;message.value='已保存';await load();emit('refresh')}
  catch(e){message.value=(e as Error).message}
  finally{busy.value=false}
}
function save(){
  const x=editing.value!, old=original.value
  if(section!=='users')return run(()=>api('/system/'+section+'/'+encodeURIComponent(x.code),'PUT',x))
  const {username,display_name,department,business_member,roles,status,is_active,password}=x
  if(!roles.length){message.value='请至少选择一个角色';return}
  if(!old)return run(()=>credentialApi('/users',{username,display_name,department,business_member,roles,status,password}))
  const changes=Object.fromEntries(Object.entries({username,display_name,department,business_member,roles,status,is_active})
    .filter(([k,v])=>JSON.stringify(old[k])!==JSON.stringify(v)))
  return run(()=>api('/users/'+old.id,'PATCH',changes))
}
function remove(x:Row){
  if(confirm('确认删除「'+(x.name||x.display_name)+'」？'))void run(()=>api(section==='users'?'/users/'+x.id:'/system/'+section+'/'+x.code,'DELETE'))
}
function toggle(group:Row[],checked:boolean){
  const x=editing.value!, keys=group.map(p=>p.code)
  x.permissions=checked?[...new Set([...x.permissions,...keys])]:x.permissions.filter((p:string)=>!keys.includes(p))
}
const groups=computed(()=> (data.value.menus||[]).filter(m=>m.page&&m.builtin).map(m=>({...m,name:m.name,code:m.code,items:data.value.permissions.filter(p=>p.menu===m.page)})))
function changePermission(p:Row,on:boolean){
  const items=data.value.permissions.filter(x=>x.menu===p.menu)
  const view=items.find(x=>x.code.endsWith(':view'))!
  toggle(on?[view,p]:p===view?items:[p],on)
}
async function preview(){
  try{
    const result=await api<{permissions:string[]}>('/system/users/'+current.value.id+'/access')
    current.value.preview=result.permissions
  }catch(e){message.value=(e as Error).message}
}
const current=computed(()=>editing.value!)
const actions:Record<string,string>={create:'新增',delete:'删除',update:'修改',reset:'重置密码'}
</script>

<template>
<section class="panel admin-panel">
  <div class="filters">
    <input v-model="search" :placeholder="section==='users'?'搜索账号或姓名':'搜索名称或编码'" aria-label="搜索"/>
    <template v-if="section==='users'">
      <select v-model="dep"><option value="">所有部门</option><option v-for="d in departments" :key="d.code" :value="d.code">{{'　'.repeat(d.level)+d.name}}</option></select>
      <select v-model="role"><option value="">所有角色</option><option v-for="r in data.roles" :key="r.code" :value="r.code">{{r.name}}</option></select>
      <select v-model="state"><option value="">所有状态</option><option>正常</option><option>锁定</option><option>停用</option></select>
    </template>
    <button v-if="can('audit')" class="secondary-button" @click="logs=!logs">{{logs?'返回列表':'变更记录'}}</button>
    <button v-if="can('create')" class="primary-button" @click="edit()">新增{{titles[section]}}</button>
  </div>
  <p v-if="message&&!editing" role="status">{{message}}</p>
  <div v-if="logs">
    <details v-for="log in data.logs" :key="log.id"><summary>{{new Date(log.created_at).toLocaleString()}} · {{log.actor}} · {{actions[log.action]}} · {{log.target}}</summary>
    <pre>{{JSON.stringify(log.changes,null,2)}}</pre></details>
    <p v-if="!data.logs?.length">暂无可见记录</p>
  </div>
  <div v-else class="scroll"><table>
    <thead><tr><th>{{titles[section]}}名称</th><th>{{section==='users'?'登录账号':'编码'}}</th>
    <th>{{({users:'部门 / 角色',roles:'数据范围 / 人数',menus:'页面',departments:'负责人',permissions:'所属菜单'} as Record<string,string>)[section]}}</th><th>状态</th><th>操作</th></tr></thead>
    <tbody><tr v-for="x in rows" :key="x.id||x.code">
      <td :style="{paddingLeft:12+(x.level||0)*22+'px'}">{{x.level?'└ ':''}}{{x.name||x.display_name}}</td>
      <td>{{x.code||x.username}}</td>
      <td v-if="section==='users'">{{name('departments',x.department)}} · {{x.roles.map((r:string)=>name('roles',r)).join('、')}}{{x.business_member?' · 业务成员':''}}</td>
      <td v-else-if="section==='roles'">{{x.shared_reports&&x.scope==='self'?'本人（周报全员）':scopes[x.scope]}} · {{root?data.people.filter(p=>p.roles.includes(x.code)).length:'—'}}</td>
      <td v-else-if="section==='menus'">{{x.page||'目录'}}{{x.hidden?' · 隐藏':''}}</td>
      <td v-else-if="section==='departments'">{{data.people.find(p=>p.id===x.leader)?.display_name||'—'}}</td>
      <td v-else>{{name('menus',x.menu)}}</td>
      <td><span :class="{ok:x.enabled??(x.is_active&&x.status==='正常')}">{{section==='users'?(x.is_active?x.status:'停用'):(x.enabled?'启用':'停用')}}</span></td>
      <td>
        <button class="mini-button" @click="edit(x)">{{can('update')&&x.code!=='super'?'编辑':'详情'}}</button>
        <button v-if="section==='roles'&&can('create')&&x.code!=='super'" class="mini-button" @click="edit(x,true)">复制</button>
        <button v-if="can('delete')&&!x.builtin&&x.code!=='beijing'&&!x.roles?.some((r:string)=>['super','admin'].includes(r))" class="mini-button danger" @click="remove(x)">删除</button>
      </td>
    </tr></tbody>
  </table><p v-if="!rows.length">暂无匹配的{{titles[section]}}</p></div>
  <div v-if="editing" class="modal-scrim" @click.self="editing=null" @keydown.esc="editing=null">
    <form class="modal editor" role="dialog" @submit.prevent="save">
      <h2>{{original?'维护':'新增'}}{{titles[section]}}</h2>
      <template v-if="section==='users'">
        <label>用户名<input v-model.trim="current.username" required :disabled="current.roles.includes('super')" pattern="[A-Za-z0-9_.\-]+"/></label>
        <label>显示姓名<input v-model.trim="current.display_name" required/></label>
        <label v-if="!original">初始密码<input type="password" v-model="current.password" minlength="6" required autocomplete="new-password"/></label>
        <label>所属部门<select v-model="current.department"><option v-for="d in departments" :key="d.code" :value="d.code" :disabled="!d.enabled">{{'　'.repeat(d.level)+d.name}}</option></select></label>
        <label>账号状态<select v-model="current.status"><option>正常</option><option>锁定</option></select></label>
        <div class="checks"><label><input v-model="current.business_member" type="checkbox"/>业务成员（参与周报与任务分配）</label>
        <label v-if="original"><input v-model="current.is_active" type="checkbox"/>启用账号</label></div>
        <fieldset><legend>所属角色</legend><div class="checks"><label v-for="r in data.roles" :key="r.code"><input v-model="current.roles" type="checkbox" :value="r.code" :disabled="!can('assign')||r.code==='super'||!r.enabled"/>{{r.name}}</label></div></fieldset>
        <details v-if="original" @toggle="preview"><summary>查看当前生效权限</summary><p>{{current.preview?.join('、')||'暂无权限'}}</p></details>
        <div class="checks" v-if="original&&can('reset')"><input placeholder="重置密码，至少 6 位" v-model="current.password" type="password" autocomplete="new-password"/>
        <button type="button" class="secondary-button" :disabled="!(current.password?.length>=6)" @click="run(()=>credentialApi('/users/'+current.id+'/password',{password:current.password}))">单独重置密码</button></div>
      </template>
      <template v-else>
        <label>名称<input v-model.trim="current.name" required maxlength="80"/></label>
        <label>编码<input v-model.trim="current.code" required :disabled="!!original" pattern="[a-z][a-z0-9_\-]{0,47}" placeholder="小写字母开头，可含数字、短横线和下划线"/></label>
        <template v-if="section==='departments'||section==='menus'">
          <label>上级<select v-model="current.parent"><option :value="null">无（顶级）</option><option v-for="d in tree(section).filter(d=>!d.page&&d.code!==current.code)" :key="d.code" :value="d.code">{{'　'.repeat(d.level)+d.name}}</option></select></label>
          <label v-if="section==='departments'">部门负责人<select v-model="current.leader"><option :value="null">未指定</option><option v-for="p in data.people" :key="p.id" :value="p.id">{{p.display_name}} ({{p.username}})</option></select></label>
          <template v-else>
            <label>页面<select v-model="current.page" :disabled="!!original"><option :value="null">目录（编辑已有页面的上级即可移动页面）</option><option v-for="m in data.menus.filter(m=>m.page&&m.builtin)" :key="m.code" :value="m.page">{{m.name}}</option></select></label>
            <label>图标<select v-model="current.icon"><option value="">默认</option><option v-for="icon in ['work','users','reports','categories','deployments']" :value="icon" :key="icon">{{name('menus',icon)}}</option></select></label>
            <label><input type="checkbox" v-model="current.hidden"/>隐藏导航入口</label>
          </template>
        </template>
        <div class="checks"><label v-if="section!=='permissions'">排序<input type="number" v-model.number="current.position" required/></label><label><input type="checkbox" v-model="current.enabled"/>启用</label></div>
        <label>备注<input v-model="current.note"/></label>
        <template v-if="section==='roles'">
          <label>数据范围<select v-model="current.scope"><option v-for="(label,key) in scopes" :key="key" :value="key">{{label}}</option></select></label>
          <label v-if="current.scope==='self'&&root"><input type="checkbox" v-model="current.shared_reports"/>周报汇总允许查看全员（兼容原周报共享规则）</label>
          <div class="checks" v-if="current.scope==='selected'"><label v-for="d in departments" :key="d.code"><input v-model="current.departments" type="checkbox" :value="d.code"/>{{d.name}}</label></div>
          <fieldset :disabled="!can('grant')||current.code==='super'"><legend>菜单与操作权限</legend>
            <details v-for="g in groups" :key="g.code"><summary><input type="checkbox" :checked="g.items.every(p=>current.permissions.includes(p.code))" :indeterminate="g.items.some(p=>current.permissions.includes(p.code))&&!g.items.every(p=>current.permissions.includes(p.code))" @change="toggle(g.items,($event.target as HTMLInputElement).checked)"/> {{g.name}}</summary>
              <div class="checks"><label v-for="p in g.items" :key="p.code"><input type="checkbox" :checked="current.permissions.includes(p.code)" @change="changePermission(p,($event.target as HTMLInputElement).checked)"/>{{p.name.split(' · ').pop()}}</label></div>
            </details>
          </fieldset>
          <p v-if="original">关联用户（在用户管理中分配） {{data.people.filter(p=>p.roles.includes(current.code)).map(p=>p.display_name).join('、')||'—'}}</p>
        </template>
      </template>
      <footer><span role="alert">{{message}}</span><button type="button" class="secondary-button" @click="editing=null">关闭</button><button v-if="can(original?'update':'create')&&current.code!=='super'" class="primary-button" :disabled="busy">保存</button></footer>
    </form>
  </div>
</section>
</template>

<style scoped>
.admin-panel{padding:20px;min-width:0}.filters,.checks,footer{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.filters{margin-bottom:18px}.filters input{flex:1;min-width:140px}.scroll{overflow:auto}
table{width:100%;border-collapse:collapse;text-align:left;white-space:nowrap}th,td,details{padding:12px;border-bottom:1px solid #e4eaf1}th{background:#f5f8fb;color:#52647a}td button{margin-right:6px}.ok{color:#08795c}
.editor{width:min(650px,94vw);max-height:90dvh;overflow:auto;display:flex;flex-direction:column;gap:14px}.editor>*{flex-shrink:0}.editor label{display:flex;align-items:center;gap:10px}.editor>label>input:not([type=checkbox]),.editor select{flex:1;min-width:0}
fieldset{border:1px solid #dce4ee;border-radius:8px;padding:12px}summary{cursor:pointer}details .checks{margin-top:10px}input[type=checkbox]{width:16px;height:16px;accent-color:#1765b6}footer{justify-content:flex-end;position:sticky;bottom:0;background:white;padding:10px 0}footer span{color:#aa3523;margin-right:auto}pre{overflow:auto;max-height:300px}
</style>

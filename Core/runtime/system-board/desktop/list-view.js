// Waiting is a task fact; a sleeping author does not mean a blocked task.
// Only explicit review requests get a decision slot, never every attachment.
(function () {
  'use strict'
  function groupOf(task) {
    if (task.needs_review || task.state==='review') return 'review'
    if (task.state==='blocked') return 'blocked'
    if (task.state==='waiting' || task.waiting) return 'waiting'
    return 'doing'
  }
  const groups=[
    ['review','待你拍板','flag'], ['doing','进行中','active'],
    ['waiting','等待中','waiting'], ['blocked','已阻塞','stop'],
  ]
  function list({el, button, icon, people, taskOpen, projectName, project}) {
    const items = people.filter(p=>!project || p.pid===project)
      .flatMap(person=>person.tasks.map(task=>({person,task})))
    const page=el('div','overview')
    const title=el('div','page-heading')
    title.append(el('h1','',project?projectName(project):'任务进展'),el('span','muted',items.length+' 项'))
    page.append(title)
    if(!items.length)page.append(el('p','muted empty-line','还没有在办任务。'))
    for (const [key,text,glyph] of groups) {
      const entries=items.filter(({task})=>groupOf(task)===key)
      if (!entries.length) continue
      const section=el('section','task-group'),heading=el('h2')
      heading.append(icon(glyph),text,el('small','',String(entries.length)))
      section.append(heading)
      for (const {person,task} of entries) {
        const row=button('',()=>taskOpen(person,task,key==='review'),'task-row')
        const text=el('span','task-text'),owner=el('span','task-owner')
        text.append(el('strong','',task.id==='ONBOARD'?'接入工位 · '+person.staff:task.title))
        if (task.waiting||task.plan) text.append(el('span','muted',task.waiting||task.plan))
        owner.append(el('span','code',person.staff),el('span','clip muted',person.role))
        row.append(text,owner,el('span','clip project-label',projectName(person.pid)),icon('next'))
        row.title=task.title+' · '+person.staff+' / '+task.id
        section.append(row)
      }
      page.append(section)
    }
    return page
  }
  if (typeof module === 'object') module.exports=list
  else window.Paoe.list=list
})()

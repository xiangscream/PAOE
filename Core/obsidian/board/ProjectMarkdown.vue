<script setup>
import {ref,watchEffect} from 'vue'
const props=defineProps(['body','path','renderMarkdown'])
const host=ref()
watchEffect(clean=>{
 if(!host.value)return
 const node=host.value.ownerDocument.createElement('div')
 host.value.replaceChildren(node)
 clean(props.renderMarkdown(node,props.body,props.path))
})
</script>
<template><div ref="host" class="markdown-rendered"></div></template>

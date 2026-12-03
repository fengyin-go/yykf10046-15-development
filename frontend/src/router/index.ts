import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import PairWorkbench from '@/views/PairWorkbench.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/pair', name: 'pair', component: PairWorkbench },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router

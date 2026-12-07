import type { LocationQueryRaw, RouteRecordRaw } from 'vue-router'

export const deploymentSections = [
  { id: 'overview', name: 'deployments-overview', label: '部署总览', icon: 'M3 4h18v12H3z M12 16v4 M8 20h8 M7 12v-2 M12 12V7 M17 12V9' },
  { id: 'plans', name: 'deployments-plans', label: '发版计划', icon: 'M4 6h16v14H4z M4 10h16 M8 4v4 M16 4v4 M9 15l2 2 4-4' },
  { id: 'memos', name: 'deployments-memos', label: '发版备忘', icon: 'M5 3h14v18H5z M8 8h8 M8 12h8 M8 16h5' },
] as const

export type DeploymentSection = typeof deploymentSections[number]['id']

export function deploymentLocation(section: DeploymentSection, query?: LocationQueryRaw) {
  return { name: `deployments-${section}`, query }
}

export const deploymentRoutes: RouteRecordRaw = {
  path: '/deployments',
  children: [
    {
      path: '',
      redirect: ({ query: { tab, ...query }, hash }) => {
        // 旧书签和已发出的任务链接仍可打开对应菜单或计划详情。
        const section = query.plan || tab === 'plans' ? 'plans' : tab === 'memos' ? 'memos' : 'overview'
        return { ...deploymentLocation(section, query), hash }
      },
    },
    ...deploymentSections.map(({ id, name }) => ({ path: id, name, component: { template: '<div />' } })),
  ],
}

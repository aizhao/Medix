export type DispatchMode = 'quick' | 'research'

export interface DispatchDecision {
  mode: DispatchMode
  reasons: string[]
}

const RESEARCH_PATTERNS: Array<{ re: RegExp; label: string }> = [
  { re: /(系统评价|荟萃分析|meta[\s-]?分析|文献综述|综述|临床指南|专家共识|循证|证据链|研究进展|前沿)/i, label: '研究型表述' },
  { re: /(疗效|有效性|安全性|不良反应|获益|风险|对比|比较|优于|非劣效|头对头)/, label: '疗效或比较问题' },
  { re: /(机制|通路|靶点|生物标志物|预后|队列研究|随机对照|RCT|真实世界)/i, label: '机制或研究设计' },
  { re: /(最新|近年|趋势|进展|202[3-9]年?)/, label: '时效性研究' },
]

export function classifyQuestion(text: string): DispatchDecision {
  const value = String(text || '').trim()
  if (!value) return { mode: 'quick', reasons: [] }
  const reasons: string[] = []
  if (value.length >= 40) reasons.push('问题较长且包含多重要求')
  if ((value.match(/[？?]/g) || []).length >= 2) reasons.push('包含多个子问题')
  for (const pattern of RESEARCH_PATTERNS) {
    if (reasons.length >= 4) break
    if (pattern.re.test(value)) reasons.push(pattern.label)
  }
  return { mode: reasons.length ? 'research' : 'quick', reasons }
}

export function decisionSummary(decision: DispatchDecision): string {
  if (decision.mode === 'research') {
    return `将发起深度研究：${decision.reasons.join('、')}`
  }
  return '将按快速循证问答处理'
}

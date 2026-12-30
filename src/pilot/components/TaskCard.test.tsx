import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import singlePage from '../../../project-context/pilot/ai/examples/K01.response.json'
import twoTasks from '../../../project-context/pilot/ai/examples/E_C01.response.json'
import twoPages from '../../../project-context/pilot/ai/examples/M06.response.json'
import type { CheckerTask } from '../api/contract'
import { TaskCard } from './TaskCard'

function render(tasks: CheckerTask[], photoCount = 1) {
  return tasks.map(task => renderToStaticMarkup(<TaskCard value={task} photoCount={photoCount} />))
}

const one = singlePage.tasks as CheckerTask[]
const two = twoTasks.tasks as CheckerTask[]
const mixed = twoPages.tasks as CheckerTask[]
const continuation = mixed[1]

test('APP-C13 frozen page and continuation combinations have the expected independent cards', () => {
  expect(render(one)).toHaveLength(1)
  expect(render(two)).toHaveLength(2)
  expect(render([continuation], 2)).toHaveLength(1)
  expect(render(mixed, 2)).toHaveLength(2)
  expect(continuation.photo_indices).toEqual([1, 2])
  expect(continuation.first_error?.photo_index).toBe(2)
})

function afterHeading(markup: string, heading: string) {
  expect(markup).toContain(heading)
  return markup.split(heading)[1].split('</section>')[0]
}

// KaTeX keeps the source in MathML, one annotation per line-wrap fragment.
function formulaSource(markup: string) {
  return [...markup.matchAll(/<annotation encoding="application\/x-tex">([^<]*)<\/annotation>/g)]
    .map(match => match[1]).join('').replace(/\s/g, '')
}

test.each([
  ['E_C01', two[0], 1],
  ['M06', continuation, 2],
] as const)('APP-C15 %s separates verified lines, the first mistake and its exact correction', (_, task, total) => {
  const [markup] = render([task], total)
  const wrong = afterHeading(markup, 'Первый неверный шаг')
  const correction = afterHeading(markup, 'Правильная запись шага')
  expect(formulaSource(wrong)).toBe(task.first_error!.wrong_latex.replace(/\s/g, ''))
  expect(formulaSource(correction)).toBe(task.first_error!.corrected_latex.replace(/\s/g, ''))
  // Both frozen examples first go wrong on line three. Line four follows from that error.
  const verified = afterHeading(markup, 'Ключевые строки')
  expect(formulaSource(verified)).toBe(task.evidence.slice(0, 2).map(line => line.latex).join('').replace(/\s/g, ''))
})

test('APP-C15 a correct report has no mistake or correction', () => {
  const [correct] = render(one)
  expect(correct).toContain('Ошибок не найдено')
  expect(correct).not.toContain('Первый неверный шаг')
  expect(correct).not.toContain('Правильная запись шага')
})

test.each([
  ['K01', one],
  ['E_C01', two],
] as const)('APP-F02 %s omits redundant references on a single photo', (_, tasks) => {
  for (const markup of render(tasks)) {
    expect(markup).toContain('Ключевые строки')
    expect(markup).not.toMatch(/Фото \d+ из \d+/)
  }
})

test.each([
  ['M06', mixed],
  ['M06 continuation only', [continuation]],
] as const)('APP-F02 %s identifies the source photo of each visible line and mistake', (_, tasks) => {
  for (const task of tasks) {
    const [markup] = render([task], 2)
    const lines = afterHeading(markup, 'Ключевые строки').split('class="task-key-line"').slice(1)
    const expected = task === continuation ? task.evidence.slice(0, 2) : task.evidence
    expect(lines).toHaveLength(expected.length)
    lines.forEach((line, i) => {
      expect(line.match(/Фото \d+ из \d+/g)).toEqual([`Фото ${expected[i].photo_index} из 2`])
    })
    if (task.first_error) {
      const mistake = afterHeading(markup, 'Первый неверный шаг')
      expect(mistake.match(/Фото \d+ из \d+/g)).toEqual(['Фото 2 из 2'])
    }
  }
})

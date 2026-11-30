import { api } from '../api.js';
import { badge, confirmDialog, field, fmtDate, h, modal, select, toast } from '../dom.js';
import { errText } from '../labels.js';
import { PRIORITY, PRIORITY_TONE, TASK_STATUS, TASK_STATUS_TONE } from '../ops-labels.js';
import { can } from '../perm.js';

export const TASK_KIND = { task: 'Задача', order: 'Предписание' };
export const TASK_SIDE = { contractor: 'Делает подрядчик', customer: 'Делает заказчик' };

/** Одна строка списка для страницы заказчика (без внутренних данных). */
export function taskRow(task, actions) {
  return h('div', { class: 'item' + (task.done ? ' is-done' : '') },
    h('div', { style: 'flex:1;min-width:0' },
      h('strong', { class: task.done ? 'struck' : '' }, task.title), ' ',
      badge(TASK_KIND[task.kind], task.kind === 'order' ? 'orange' : ''), ' ',
      badge(TASK_SIDE[task.side], task.side === 'customer' ? 'blue' : ''),
      task.done ? [' ', badge('Выполнено', 'green')] : null,
      task.overdue ? [' ', badge('Просрочено', 'red')] : null,
      task.source === 'customer' ? [' ', badge('От заказчика', 'blue')] : null,
      h('p', { class: 'muted' }, task.due_date ? `Срок: ${fmtDate(task.due_date)}` : 'Без срока', task.author ? ` · ${task.author}` : '', task.note ? ` · ${task.note}` : ''),
    ),
    actions || null,
  );
}

/** Какие переходы статуса показать этому человеку для этой задачи. */
function transitions(task, ctx) {
  const review = can(ctx, 'tasks.review');
  const out = [];
  const s = task.status;
  if (s === 'new' || s === 'rejected' || s === 'done') out.push({ to: 'in_progress', label: s === 'done' ? 'Вернуть в работу' : 'В работу', primary: s !== 'done' });
  if (s === 'in_progress' || s === 'new') out.push({ to: 'waiting_materials', label: 'Нет материалов', reason: 'Чего не хватает?' });
  if (s === 'waiting_materials') out.push({ to: 'in_progress', label: 'Материалы есть', primary: true });
  if (['new', 'in_progress', 'rejected'].includes(s)) out.push({ to: 'in_review', label: 'На проверку', primary: task.requires_review });
  if (['new', 'in_progress'].includes(s) && !task.requires_review) out.push({ to: 'done', label: 'Выполнено', primary: true });
  if (s === 'in_review' && review) {
    out.push({ to: 'done', label: 'Принять', primary: true });
    out.push({ to: 'rejected', label: 'Вернуть', reason: 'Что исправить?', bad: true });
  }
  return out;
}

function reasonModal(title, prompt, onSend) {
  const input = h('input', { maxlength: '300', 'aria-label': prompt, placeholder: prompt });
  const dialog = modal(title, h('div', null, input, h('div', { class: 'actions' }, h('button', { class: 'btn primary', type: 'button', onclick: async () => {
    if (!input.value.trim()) { input.focus(); return; }
    await onSend(input.value.trim());
    dialog.close();
  } }, 'Отправить'))));
}

function taskModal(task, project, people, stages, onDone) {
  const isNew = !task;
  const error = h('div', { class: 'error hidden', role: 'alert' });
  const peopleOptions = { '': 'Не назначен', ...Object.fromEntries(people.map((m) => [String(m.id), m.name])) };
  const stageOptions = { '': 'Без этапа', ...Object.fromEntries(stages.map((s) => [String(s.id), s.name])) };
  const review = h('input', { type: 'checkbox', name: 'requires_review', checked: task ? task.requires_review : false });
  const form = h(
    'form',
    { novalidate: true },
    error,
    field('Что нужно сделать', h('input', { name: 'title', required: true, maxlength: '300', value: task ? task.title : '', placeholder: 'Например: Подготовить фундамент до 10 ноября' })),
    h('div', { class: 'row' },
      h('div', { style: 'flex:1;min-width:140px' }, field('Вид', select({ task: 'Задача', order: 'Предписание' }, task ? task.kind : 'task', { name: 'kind' }))),
      h('div', { style: 'flex:1;min-width:140px' }, field('Кто делает', select(TASK_SIDE, task ? task.side : 'contractor', { name: 'side' }))),
    ),
    h('div', { class: 'row' },
      h('div', { style: 'flex:1;min-width:140px' }, field('Исполнитель', select(peopleOptions, task && task.assignee_id ? String(task.assignee_id) : '', { name: 'assignee_id' }))),
      h('div', { style: 'flex:1;min-width:140px' }, field('Приоритет', select(PRIORITY, task ? task.priority : 'normal', { name: 'priority' }))),
    ),
    h('div', { class: 'row' },
      h('div', { style: 'flex:1;min-width:140px' }, field('Начало', h('input', { name: 'start_date', type: 'date', value: task && task.start_date ? task.start_date : '' }))),
      h('div', { style: 'flex:1;min-width:140px' }, field('Срок', h('input', { name: 'due_date', type: 'date', value: task && task.due_date ? task.due_date : '' }))),
    ),
    field('Этап графика', select(stageOptions, task && task.stage_id ? String(task.stage_id) : '', { name: 'stage_id' })),
    field('Пояснение', h('input', { name: 'note', maxlength: '1000', value: task ? task.note : '', placeholder: 'Необязательно' })),
    h('label', { class: 'check-row' }, review, ' Результат нужно проверить и принять'),
    h('div', { class: 'actions' },
      h('button', { class: 'btn primary', type: 'submit' }, isNew ? 'Добавить' : 'Сохранить'),
      task ? h('button', { class: 'btn bad', type: 'button', onclick: () => confirmDialog('Удалить?', `«${task.title}» исчезнет и у заказчика.`, 'Удалить', async () => {
        try { await api.del(`/site-tasks/${task.id}`); dialog.close(); toast('Удалено'); onDone(); } catch (e) { toast(errText(e), 'bad'); }
      }) }, 'Удалить') : null,
    ),
  );
  const dialog = modal(isNew ? 'Новая задача' : 'Задача', form);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    error.classList.add('hidden');
    const title = form.elements.title.value.trim();
    if (!title) { error.textContent = 'Напишите, что нужно сделать.'; error.classList.remove('hidden'); return; }
    const num = (v) => (v ? Number(v) : null);
    const body = {
      title, kind: form.elements.kind.value, side: form.elements.side.value, due_date: form.elements.due_date.value || null, start_date: form.elements.start_date.value || null,
      note: form.elements.note.value.trim(), priority: form.elements.priority.value, assignee_id: num(form.elements.assignee_id.value), stage_id: num(form.elements.stage_id.value),
      requires_review: review.checked,
    };
    try {
      if (isNew) await api.post(`/projects/${project.id}/site-tasks`, body);
      else await api.patch(`/site-tasks/${task.id}`, body);
      dialog.close();
      toast(isNew ? 'Добавлено' : 'Сохранено');
      onDone();
    } catch (e) {
      error.textContent = errText(e);
      error.classList.remove('hidden');
    }
  });
}

export async function siteTasksTab(box, project, ctx) {
  let filter = 'open';
  async function render() {
    const [tasks, people, schedule] = await Promise.all([api.get(`/projects/${project.id}/site-tasks`), api.get('/team'), api.get(`/projects/${project.id}/stages`)]);
    const editable = can(ctx, 'sitetasks.write');
    const reload = () => render().catch((e) => toast(errText(e), 'bad'));
    const shown = tasks.filter((t) => (filter === 'open' ? !t.done : filter === 'review' ? t.status === 'in_review' : filter === 'mine' ? t.assignee_id === ctx.me.id && !t.done : true));
    const open = tasks.filter((t) => !t.done).length;
    const chip = (key, text) => h('button', { class: 'chip' + (filter === key ? ' on' : ''), type: 'button', onclick: () => { filter = key; render(); } }, text);
    box.replaceChildren(
      h('div', { class: 'row', style: 'justify-content:space-between;align-items:center;margin-bottom:8px' },
        h('p', { class: 'muted', style: 'margin:0' }, tasks.length ? `Открыто: ${open} из ${tasks.length}. Задачи с пометкой заказчика видны ему по ссылке.` : 'Общие задачи и предписания. Их видит и заказчик по своей ссылке.'),
        editable ? h('button', { class: 'btn primary', id: 'add-site-task', type: 'button', onclick: () => taskModal(null, project, people, schedule.stages, reload) }, '+ Задача') : null,
      ),
      h('div', { class: 'row', style: 'margin-bottom:8px' }, chip('open', 'Открытые'), chip('mine', 'Мои'), chip('review', 'На проверке'), chip('all', 'Все')),
      shown.length ? h('div', { class: 'list' }, shown.map((t) => staffRow(t, ctx, editable, () => taskModal(t, project, people, schedule.stages, reload), reload)))
        : h('div', { class: 'empty' }, h('p', null, tasks.length ? 'В этом списке пусто.' : 'Задач пока нет. Добавьте первую: заказчик увидит её по своей ссылке.')),
    );
  }
  await render();
}

function staffRow(t, ctx, editable, edit, reload) {
  const mine = t.assignee_id === ctx.me.id;
  const moves = (editable || mine || can(ctx, 'tasks.review')) ? transitions(t, ctx) : [];
  const go = (move) => async () => {
    const send = async (reason) => { try { await api.post(`/site-tasks/${t.id}/status`, { status: move.to, reason: reason || '' }); reload(); } catch (e) { toast(errText(e), 'bad'); } };
    if (move.reason) reasonModal(move.label, move.reason, send); else await send('');
  };
  return h('div', { class: 'item col-item' + (t.done ? ' is-done' : '') },
    h('div', { style: 'flex:1;min-width:0' },
      h('strong', { class: t.done ? 'struck' : '' }, t.title), ' ',
      badge(TASK_STATUS[t.status] || t.status, TASK_STATUS_TONE[t.status] || ''), ' ',
      t.priority !== 'normal' ? [badge(PRIORITY[t.priority], PRIORITY_TONE[t.priority]), ' '] : null,
      badge(TASK_KIND[t.kind], t.kind === 'order' ? 'orange' : ''), ' ', badge(TASK_SIDE[t.side], t.side === 'customer' ? 'blue' : ''),
      t.overdue ? [' ', badge('Просрочено', 'red')] : null, t.source === 'customer' ? [' ', badge('От заказчика', 'blue')] : null,
      h('p', { class: 'muted' }, [t.assignee_name ? `Исполнитель: ${t.assignee_name}` : 'Исполнитель не назначен', t.due_date ? `срок ${fmtDate(t.due_date)}` : 'без срока', t.requires_review ? 'с проверкой' : '', t.note].filter(Boolean).join(' · ')),
      t.reason ? h('p', { class: 'reason' }, t.reason) : null,
    ),
    h('div', { class: 'row' },
      moves.map((m) => h('button', { class: 'btn small' + (m.primary ? ' primary' : '') + (m.bad ? ' bad' : ''), type: 'button', onclick: go(m) }, m.label)),
      editable ? h('button', { class: 'btn small', type: 'button', onclick: edit }, 'Изменить') : null,
    ),
  );
}

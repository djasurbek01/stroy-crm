import { api } from '../api.js';
import { badge, field, h, modal, select, toast } from '../dom.js';
import { PROJECT_STATUS, errText } from '../labels.js';
import { can } from '../perm.js';
import { contractsTab } from './contracts.js';
import { documentsTab } from './documents.js';
import { purchasesTab } from './purchases.js';
import { scheduleTab } from './stages.js';
import { siteTasksTab } from './sitetasks.js';
import { reportsTab } from './reports.js';
import { projDocsTab } from './projdocs.js';
import { chatTab } from './chat.js';
import { feedTab } from './feed.js';
import { qualityTab } from './quality.js';
import { financeTab } from './finance.js';
import { estimatesTab } from './estimates.js';
import { projectMaterialsTab } from './warehouse.js';

const TABS = {
  schedule: ['График', scheduleTab],
  tasks: ['Задачи', siteTasksTab],
  reports: ['Фото и видео', reportsTab],
  projdocs: ['Проект', projDocsTab],
  chat: ['Чат', chatTab],
  feed: ['Лента', feedTab],
  quality: ['Приёмка', qualityTab, 'inspections.read'],
  documents: ['Документы', documentsTab],
  contracts: ['Договоры', contractsTab],
  purchases: ['Закупки', purchasesTab],
  materials: ['Материалы', projectMaterialsTab, 'materials.read'],
  estimates: ['Смета', estimatesTab, 'estimates.read'],
  finance: ['Финансы', financeTab, 'finance.read'],
};

async function editProject(project, ctx) {
  const people = await api.get('/team');
  const who = { '': 'Не назначен', ...Object.fromEntries(people.map((m) => [String(m.id), m.name])) };
  const name = h('input', { name: 'name', maxlength: '200', value: project.name });
  const address = h('input', { name: 'address', maxlength: '300', value: project.address || '' });
  const status = select(PROJECT_STATUS, project.status, { name: 'status' });
  const manager = select(who, project.manager_id ? String(project.manager_id) : '', { name: 'manager_id' });
  const foreman = select(who, project.foreman_id ? String(project.foreman_id) : '', { name: 'foreman_id' });
  const contract = h('input', { name: 'contract_value', type: 'number', min: '0', step: '1000', value: project.contract_value ? String(project.contract_value) : '' });
  const error = h('div', { class: 'error hidden', role: 'alert' });
  const submit = async (e) => {
    e.preventDefault();
    const num = (v) => (v ? Number(v) : null);
    const body = { name: name.value.trim(), address: address.value.trim(), status: status.value, manager_id: num(manager.value), foreman_id: num(foreman.value) };
    if (contract.value !== '') body.contract_value = Number(contract.value);
    if (!body.name) { error.textContent = 'Напишите название объекта.'; error.classList.remove('hidden'); return; }
    try { await api.patch(`/projects/${project.id}`, body); dialog.close(); toast('Сохранено'); ctx.go(location.hash); } catch (err) { error.textContent = errText(err); error.classList.remove('hidden'); }
  };
  const form = h('form', { novalidate: true, onsubmit: submit }, error, field('Название', name), field('Адрес', address), field('Стадия', status),
    field('Руководитель проекта', manager), field('Прораб', foreman), can(ctx, 'finance.read') ? field('Стоимость по договору, ₽', contract) : null,
    h('div', { class: 'actions' }, h('button', { class: 'btn primary', type: 'submit' }, 'Сохранить')));
  const dialog = modal('Объект', form);
}

function confirmDeleteDemo(ctx) {
  const body = h(
    'div',
    null,
    h('p', null, 'Демо-объект и все его примеры будут удалены. Ваши настоящие объекты не затронуты.'),
    h(
      'div',
      { class: 'actions' },
      h(
        'button',
        {
          class: 'btn bad',
          type: 'button',
          onclick: async () => {
            try {
              await api.del('/demo');
              dialog.close();
              toast('Демо удалено');
              ctx.go('#/objects');
            } catch (error) {
              toast(errText(error), 'bad');
            }
          },
        },
        'Удалить демо',
      ),
      h('button', { class: 'btn', type: 'button', onclick: () => dialog.close() }, 'Оставить'),
    ),
  );
  const dialog = modal('Удалить демо-объект?', body);
}

export async function projectPage(ctx, id, tab) {
  const project = await api.get(`/projects/${id}`);
  const tabs = Object.entries(TABS).filter(([, [, , cap]]) => !cap || can(ctx, cap));
  const current = tabs.some(([key]) => key === tab) ? tab : 'documents';
  const page = h('div');

  page.append(
    h('a', { href: '#/objects', class: 'muted' }, '← Все объекты'),
    h(
      'div',
      { class: 'page-head', style: 'margin-top:8px' },
      h(
        'div',
        null,
        h('h1', null, project.name),
        h(
          'p',
          { class: 'muted' },
          project.address || 'Адрес не указан',
          ' ',
          badge(PROJECT_STATUS[project.status] || project.status),
          ' ',
          project.is_demo ? badge('Демо', 'orange') : null,
        ),
      ),
      h(
        'div',
        { class: 'row' },
        can(ctx, 'projects.write') ? h('button', { class: 'btn small', id: 'edit-project', type: 'button', onclick: () => editProject(project, ctx).catch((e) => toast(errText(e), 'bad')) }, 'Изменить') : null,
        can(ctx, 'money.read') ? h('a', { class: 'btn small', href: `/export.xlsx?project_id=${id}` }, 'Выгрузить для 1С') : null,
        project.is_demo && can(ctx, 'demo.manage')
          ? h('button', { class: 'btn small', type: 'button', onclick: () => confirmDeleteDemo(ctx) }, 'Удалить демо')
          : null,
      ),
    ),
    h(
      'nav',
      { class: 'tabs', 'aria-label': 'Разделы объекта' },
      tabs.map(([key, [label]]) =>
        h(
          'a',
          { class: 'tab' + (key === current ? ' active' : ''), id: `tab-${key}`, href: `#/project/${id}/${key}` },
          label,
        ),
      ),
    ),
  );

  const box = h('div');
  page.append(box);
  await TABS[current][1](box, project, ctx);
  // на телефоне вкладок больше, чем влезает: показываем активную, остальные видны по прокрутке
  setTimeout(() => { const active = page.querySelector('.tab.active'); if (active) active.scrollIntoView({ inline: 'center', block: 'nearest' }); }, 0);
  return page;
}

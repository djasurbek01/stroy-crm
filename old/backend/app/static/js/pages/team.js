import { api } from '../api.js';
import { badge, field, h, modal, select, toast } from '../dom.js';
import { PLAN_NAMES, ROLES, errText } from '../labels.js';
import { can } from '../perm.js';

const USER_LIMITS = { start: 5, business: 100 };
const ROLE_HELP = {
  manager: 'сделки, контакты, аналитика',
  foreman: 'документы, закупки, задачи на объекте',
  buyer: 'закупки, договоры, документы',
  accountant: 'платежи, выписки, выгрузка для 1С',
  pm: 'объекты, график, задачи, приёмка, бюджет',
  storekeeper: 'склад: приход, выдача, остатки',
};

async function telegramCard() {
  const status = await api.get('/telegram/status');
  const box = h('div', { class: 'card', style: 'margin-bottom:20px' }, h('h2', null, 'Уведомления в Telegram'));
  async function link() {
    try {
      const { link: url } = await api.post('/telegram/link');
      window.open(url, '_blank', 'noopener');
      toast('Откройте Telegram и нажмите «Запустить». Потом обновите эту страницу.');
    } catch (error) {
      toast(errText(error), 'bad');
    }
  }
  if (!status.enabled) {
    box.append(h('p', { class: 'muted' }, 'Сюда будут приходить сроки, согласования и оплаты. Подключение к Telegram пока не настроено.'));
  } else if (status.linked) {
    box.append(
      h('p', null, 'Подключено. Сюда приходят согласования, оплаты по счетам и сводка по срокам.'),
      h('button', { class: 'btn small', type: 'button', onclick: async () => { await api.del('/telegram/link'); toast('Отключено'); box.replaceWith(await telegramCard()); } }, 'Отключить'),
    );
  } else {
    box.append(
      h('p', { class: 'muted' }, 'Получайте в Telegram: что ждёт вашего согласования, оплаты по счетам и сводку по срокам.'),
      h('button', { class: 'btn primary', id: 'tg-link', type: 'button', onclick: link }, 'Подключить Telegram'),
    );
  }
  return box;
}

function passwordModal(member) {
  const form = h(
    'form',
    { novalidate: true },
    h('p', { class: 'muted' }, `Новый пароль для сотрудника ${member.name}. Передайте его лично: вход на других устройствах сотрудника закроется.`),
    h('div', { class: 'error hidden', role: 'alert' }),
    field('Новый пароль', h('input', { name: 'password', type: 'text', autocomplete: 'off', required: true }), 'Не короче 8 символов, буквы и цифры'),
    h('div', { class: 'actions' }, h('button', { class: 'btn primary', type: 'submit' }, 'Сменить пароль')),
  );
  const dialog = modal(`Пароль: ${member.name}`, form);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const errorBox = form.querySelector('.error');
    errorBox.classList.add('hidden');
    try {
      await api.post(`/team/${member.id}/password`, { password: form.elements.password.value });
      dialog.close();
      toast('Пароль изменён');
    } catch (error) {
      errorBox.textContent = errText(error);
      errorBox.classList.remove('hidden');
    }
  });
}

export async function teamPage(ctx) {
  const members = await api.get('/team');
  const tgCard = await telegramCard();
  const plan = ctx.me.plan;
  const manage = can(ctx, 'team.manage');
  const page = h(
    'div',
    null,
    h(
      'div',
      { class: 'page-head' },
      h(
        'div',
        null,
        h('h1', { class: 'page-title' }, 'Команда'),
        h('p', { class: 'muted' }, `Пакет «${PLAN_NAMES[plan] || plan}»: сотрудников ${members.length} из ${USER_LIMITS[plan] || '—'}. `, h('a', { href: '#/plans' }, 'О пакетах')),
      ),
    ),
    h(
      'div',
      { class: 'list', style: 'margin-bottom:20px' },
      members.map((m) =>
        h(
          'div',
          { class: 'item' },
          h('div', null, h('div', { class: 'title' }, m.name), h('div', { class: 'meta' }, m.email)),
          h(
            'div',
            { class: 'side-info' },
            badge(ROLES[m.role] || m.role, m.role === 'owner' ? 'orange' : ''),
            manage && m.id !== ctx.me.id ? h('button', { class: 'btn small', type: 'button', onclick: () => passwordModal(m) }, 'Сменить пароль') : null,
          ),
        ),
      ),
    ),
  );

  page.append(tgCard);

  if (!manage) {
    page.append(h('p', { class: 'muted' }, 'Добавлять сотрудников может владелец.'));
    return page;
  }

  const roleOptions = Object.fromEntries(Object.entries(ROLES).filter(([key]) => key !== 'owner').map(([key, name]) => [key, `${name}: ${ROLE_HELP[key]}`]));
  const form = h(
    'form',
    { class: 'card', novalidate: true },
    h('h2', null, 'Добавить сотрудника'),
    h('div', { class: 'error hidden', role: 'alert' }),
    field('Имя', h('input', { name: 'name', required: true })),
    field('Email', h('input', { name: 'email', type: 'email', required: true })),
    field('Роль', select(roleOptions, 'foreman', { name: 'role' }), 'От роли зависит, что сотрудник видит и может делать'),
    field('Пароль для входа', h('input', { name: 'password', type: 'text', autocomplete: 'off', required: true }), 'Не короче 8 символов, буквы и цифры. Передайте его сотруднику, потом он сам сменит в профиле.'),
    h('button', { class: 'btn primary', type: 'submit' }, 'Добавить'),
  );
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const errorBox = form.querySelector('.error');
    errorBox.classList.add('hidden');
    try {
      await api.post('/team', {
        name: form.elements.name.value.trim(),
        email: form.elements.email.value.trim(),
        role: form.elements.role.value,
        password: form.elements.password.value,
      });
      toast('Сотрудник добавлен');
      ctx.go('#/team');
    } catch (error) {
      errorBox.textContent = errText(error);
      errorBox.classList.remove('hidden');
    }
  });
  page.append(form);
  return page;
}

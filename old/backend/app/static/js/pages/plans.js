import { badge, h } from '../dom.js';

const PLANS = [
  {
    key: 'start',
    name: 'Старт',
    who: 'Малые подрядчики и частные дома',
    items: ['До 3 объектов', 'До 5 сотрудников', 'Документы, договоры, закупки', 'Загрузка из Excel'],
  },
  {
    key: 'business',
    name: 'Бизнес',
    who: 'Средние застройщики и подрядчики',
    items: ['До 100 объектов и 100 сотрудников', 'Согласование документов с историей', 'Роли: владелец, прораб, снабженец', 'Всё из пакета «Старт»'],
  },
  {
    key: 'corporate',
    name: 'Корпорация',
    who: 'Крупные застройщики',
    items: ['Подключение под ваши процессы', 'Вход через корпоративную учётную запись (в планах)', 'Обмен с 1С и ЭДО (в планах)', 'Размещение на вашем сервере (в планах)'],
  },
];

export function plansPage(ctx) {
  return h(
    'div',
    null,
    h('div', { class: 'page-head' }, h('div', null, h('h1', { class: 'page-title' }, 'Пакеты'), h('p', { class: 'muted' }, 'Чем больше стройка, тем больше возможностей. Сменить пакет можно в любой момент.'))),
    h(
      'div',
      { class: 'plans' },
      PLANS.map((plan) =>
        h(
          'div',
          { class: 'card plan' + (plan.key === ctx.me.plan ? ' current' : '') },
          h('h2', null, plan.name, ' ', plan.key === ctx.me.plan ? badge('Ваш пакет', 'orange') : null),
          h('p', { class: 'muted' }, plan.who),
          h('ul', null, plan.items.map((text) => h('li', null, text))),
          plan.key === 'corporate'
            ? h('p', { class: 'muted' }, 'Условия обсуждаем индивидуально.')
            : plan.key === ctx.me.plan
              ? null
              : h('p', { class: 'muted' }, 'Подключение пакета: свяжитесь с нами.'),
        ),
      ),
    ),
  );
}

// Тесты чистых функций интерфейса. Запуск: node --test tests-js
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { automationNotes, initials } from '../backend/app/static/js/deal-util.js';
import { fmtDate, fmtMoney, plural } from '../backend/app/static/js/dom.js';
import { errText } from '../backend/app/static/js/labels.js';
import { can } from '../backend/app/static/js/perm.js';

test('plural: склонение по числу', () => {
  const forms = ['сделка', 'сделки', 'сделок'];
  const expected = { 0: 'сделок', 1: 'сделка', 2: 'сделки', 4: 'сделки', 5: 'сделок', 11: 'сделок', 12: 'сделок', 14: 'сделок', 21: 'сделка', 22: 'сделки', 25: 'сделок', 101: 'сделка', 111: 'сделок', 112: 'сделок' };
  for (const [n, word] of Object.entries(expected)) assert.equal(plural(Number(n), forms), word, `n=${n}`);
});

test('fmtDate: ISO в дд.мм.гггг и пустое значение', () => {
  assert.equal(fmtDate('2026-10-15'), '15.10.2026');
  assert.equal(fmtDate('2026-10-15T19:23:00'), '15.10.2026');
  assert.equal(fmtDate(null), '');
  assert.equal(fmtDate(''), '');
});

test('fmtMoney: рубли с разделителями и без NaN', () => {
  const norm = (s) => s.replace(/\s/g, ' ');
  assert.equal(norm(fmtMoney(1850000)), '1 850 000 ₽');
  assert.equal(norm(fmtMoney(0)), '0 ₽');
  assert.equal(norm(fmtMoney(null)), '0 ₽');
  assert.equal(norm(fmtMoney(1234.5)), '1 234,5 ₽');
  assert.ok(!fmtMoney(undefined).includes('NaN'));
});

test('initials: две буквы из имени', () => {
  assert.equal(initials('Иван Петров'), 'ИП');
  assert.equal(initials('иван'), 'И');
  assert.equal(initials('Анна Мария Смирнова'), 'АМ');
  assert.equal(initials(''), '?');
  assert.equal(initials(undefined), '?');
});

test('automationNotes: только свежие действия автоматики, старые не повторяются', () => {
  const events = [
    { kind: 'automation', text: 'Поставлено задач: 2' },
    { kind: 'automation', text: 'Создан объект' },
    { kind: 'moved', text: 'Этап: A → B' },
    { kind: 'automation', text: 'Старое действие' },
  ];
  assert.deepEqual(automationNotes({ events }), ['Создан объект', 'Поставлено задач: 2']);
  assert.deepEqual(automationNotes({ events: [{ kind: 'note', text: 'заметка' }, ...events] }), []); // после заметки старое не всплывает
  assert.deepEqual(automationNotes({ events: [] }), []);
});

test('errText: знакомые коды переводятся, незнакомые не ломают интерфейс', () => {
  assert.match(errText({ code: 'too_many_attempts' }), /15 минут/);
  assert.match(errText({ code: 'weak_password' }), /8 символов/);
  assert.match(errText({ code: 'document_has_payments' }), /оплаты/);
  assert.match(errText({ code: 'совсем_неизвестный_код' }), /Что-то пошло не так/);
  assert.match(errText(undefined), /Что-то пошло не так/);
  assert.match(errText(null), /Что-то пошло не так/);
});

test('can: права берутся из ответа сервера', () => {
  const ctx = { me: { can: ['deals.write', 'money.read'] } };
  assert.equal(can(ctx, 'deals.write'), true);
  assert.equal(can(ctx, 'audit.read'), false);
  assert.equal(can({ me: null }, 'deals.write'), false);
  assert.equal(can({ me: {} }, 'deals.write'), false);
});

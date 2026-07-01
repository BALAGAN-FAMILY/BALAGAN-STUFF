# Платёжная система BALAGAN

Провайдер: **Robokassa**.  
Интеграция через webhook (ResultURL).

---

## Поток оплаты

```
1. Пользователь: /buy → выбор тарифа
2. Telegram Bot → POST /api/v1/payments/initiate { telegram_id, plan_code }
3. Backend:
   - Находит/создаёт пользователя
   - Создаёт payment (status=pending)
   - Генерирует Robokassa invoice URL
   - Возвращает { payment_url }
4. Telegram Bot → пользователь: ссылка на оплату
5. Пользователь → Robokassa: оплата (вне системы)
6. Robokassa → POST /webhooks/robokassa (ResultURL)
7. Backend:
   - Проверяет MD5 подпись
   - Ищет payment по idempotency_key (InvId)
   - Записывает payment_event (идемпотентность)
   - Если уже completed → 200 OK, выход
   - UPDATE payment: status=completed
   - subscription_service.activate(user_id, plan)
   - provisioning_service.schedule_all_nodes(user_id)
   - audit_log запись
8. Provisioner: выполняет задачи, активирует VPN-клиентов на нодах
```

---

## Robokassa: интеграция

### Создание invoice

```
URL: https://auth.robokassa.ru/Merchant/Index.aspx
Параметры:
  MerchantLogin = {ROBOKASSA_MERCHANT_LOGIN}
  OutSum        = {сумма в рублях, например "200.00"}
  InvId         = {payment.id, наш уникальный ID}
  Description   = "BALAGAN VPN: {plan.display_name}"
  SignatureValue = MD5({MerchantLogin}:{OutSum}:{InvId}:{Password1})
  Culture       = ru
  Encoding      = utf-8
```

### Webhook (ResultURL)

Backend принимает POST на `/webhooks/robokassa`:

```
OutSum        = {сумма}
InvId         = {наш payment.id}
SignatureValue = MD5({OutSum}:{InvId}:{Password2})
```

Проверка подписи:
```python
expected = md5(f"{out_sum}:{inv_id}:{password2}").hexdigest().upper()
assert expected == signature_value.upper()
```

### Ответ на webhook

Robokassa ожидает в теле ответа:
```
OK{InvId}
```

Например: `OK12345`

---

## Идемпотентность

Robokassa может прислать один и тот же webhook несколько раз.  
Защита двухуровневая:

1. `payment_events`: `UNIQUE(provider, provider_event_id)` — дублирующий INSERT упадёт.
2. `payments.idempotency_key`: если payment уже `completed` → ответить `OK{InvId}` без повторной обработки.

---

## Admin grant

Для бесплатного доступа (тесты, подарки):

```
provider = 'admin_grant'
idempotency_key = 'admin_{uuid}'
amount_kopecks = 0
```

Обрабатывается той же логикой subscription_service.activate().

---

## Переменные окружения

```
ROBOKASSA_MERCHANT_LOGIN=
ROBOKASSA_PASSWORD1=       # для создания invoice
ROBOKASSA_PASSWORD2=       # для проверки webhook
ROBOKASSA_TEST_MODE=true   # true на этапе разработки
```

# Dui Area Telegram store

Open [Dui Area](https://t.me/DuiAreaBot?start=shop) in a private chat and tap Start. Pick English or မြန်မာ. The language button is always available. Product names and SKUs are shown as entered. Admin controls are in English.

## Shopping

Choose a category, then an item. Buy puts one unit in the basket and returns to the list. Back returns without adding it. To buy another unit, select the item again. Remove clears that SKU from the basket. Only Confirm order reserves stock. Checkout asks for the recipient, phone, address and payment method. Abandoned checkout details expire after 30 minutes and are cleaned up on a five-minute timer. My orders shows only the current buyer’s orders.

## Running the shop

- Under Manage stock, use Add product or Restock existing SKU. Upload a photo under 2 MB or skip it. Use a separate SKU for each size or color. Stock is independent of the POS.
- The owner can open Manage admins and choose Invite admin. Open the one-use link on the other account within 15 minutes, tap Start, then verify the account ID and approve on the owner account. Invited admins can handle all orders and stock and view customers' details. Only the owner can invite or remove admins, set wallet numbers or replace the catalog. Removing access cannot retract messages already received in Telegram.
- The owner can enter KBZPay and WavePay receiving phone numbers in Manage stock → Payment settings. Never provide a password, PIN or OTP. Customers see the applicable number after acceptance. If none is set, arrange payment directly. Wallet settlement and cash on delivery are manual. Check the payment before tapping Confirm payment received. No payment API is connected.
- All admins receive new order cards. Use Accept or Reject. Reject restores reserved stock. After accepting, confirm delivery fees with the customer and use Out for delivery, then Delivered. Telegram profile links depend on privacy settings. Use the phone number supplied at checkout if needed. Orders lists active orders and links to history. Check there if a notification is missed.
- Confirmed orders and contact details remain in SQLite for order history. Keep the hosting account and admin chats private. Never send confidential customer data to the public repository.

## Catalog replacement

Use Export Telegram catalog on this branch of Dui POS in the browser that holds the inventory. Reconcile accepted orders in POS before exporting. The owner can use Manage stock → Import POS catalog or send the JSON document with caption /import. **Import replaces all stock and clears all baskets.** Resolve pending orders first. Limit 10 MB, 1–500 products. Categories are inferred unless shopCategory is specified.

## Deployment

Deploy the telegram directory with its Dockerfile. Use a single polling instance with a persistent /data mount. Set TELEGRAM_BOT_TOKEN and TELEGRAM_OWNER_ID privately in Railway. Get the owner ID with /id. Disable competing polling processes and webhooks for this token. Keep DUI_RESET_LEGACY disabled during routine deployments. It was a one-time migration switch for the initial test catalog only. Run python -m unittest -v in this directory for offline tests.

# Notifications and activity marks

## What
- Push notifications when a Code session needs the user's OK, and when a chat reply, a Code turn or an
  Image mode batch finishes (or fails).
- Marks on sidebar rows, the Chat / Image / Code tabs and the narrow-screen menu button: a spinner while
  working, a pulsing amber dot while waiting for an OK, an accent dot (red on error) for finished but not
  yet seen.

## Calls made
- **One server module, `notify.py`.** Chat jobs, the Code bridge and the image queue report states
  (`running`, `waiting`, `done`, `error`, or none) per account; the module stores them, serves them to
  pages, and sends pushes. Running/waiting states aren't persisted (they belong to the live process);
  finished ones are, in `data/activity.json`, for 3 days unseen or 1 hour after being seen.
- **Seen is per account, not per device.** Opening a finished chat on the phone clears its mark on the
  laptop, like an unread mark. A waiting item can't be "seen" away; only answering clears it.
- **Long poll, not another SSE stream.** `GET /api/activity?v=N` waits up to 25 s. Pages poll only while
  visible, so a hidden tab holds no connection, and phones (which drop background connections) refetch
  on return.
- **No push while the user is using the app.** Pages report presence (visible, focused, input in the last
  two minutes) every 20 s and on blur/hide; while any page of the account was in use in the last 45 s,
  pushes are held back. The marks and an in-page notice cover that case.
- **In-page notices, not a toast.** Each Code session waiting for an OK that isn't on screen gets a card:
  "<title> needs your OK · <what it asks>" clamped to two lines, and a square button on the right that
  opens it. On desktop the cards dock at the bottom of the sidebar (three at most), with a close button on
  the card's corner on hover; where there is no sidebar column (phones, Image mode) the newest is pinned
  under the top bar, with a "+N" count, and sits under the slide-out list. On touch screens that card is
  swiped up to hide (a grab handle shows it can be; a short drag springs back) instead of a small close
  button, which stays for screen readers only. A card goes when the request is answered anywhere or the session is
  opened; closing one hides that request only (per tab), so the next request shows again.
- **Web Push done by hand with `cryptography`** (RFC 8291 aes128gcm + RFC 8292 VAPID, ~80 lines) instead of
  pywebpush and its dependencies. Tested against the RFC 8291 example vector byte for byte.
- **Push endpoints are allow-listed** (Apple, Google, Mozilla, Microsoft push hosts over https), so a page
  can't make the server POST to arbitrary URLs. 404/410 from a push service drops the subscription.
- **VAPID subject is the site's https origin** from the Host header (Apple rejects bad subjects); no email
  address in config.
- **Every push shows a notification.** Safari revokes subscriptions that push silently, so the service
  worker never skips one; suppression happens on the server instead.
- **Image mode is one item per account** ("Image"): running while the account's Image-mode queue has
  work, then one push for the batch ("3 images are ready"). Images Qwen makes inside a chat are part of
  that chat's reply.
- **Per-device prefs, per event and channel.** Settings → Notifications has a row per event (Needs your OK,
  Chat replies, Code tasks, Images; the Code rows only for Code users) with an In app and a System
  switch. In-app choices stay in the browser; system ones go with the push subscription and the server
  filters by the item's kind. Subscriptions saved by older pages ({waiting, done}) still work: "done"
  stands for chats, Code and images. The System column is greyed out until system notifications are on.
- **In-app cards for finished work**: a chat, Code turn or image batch that finishes while the app is open
  (or comes back from the background) gets a card for 12 s, coloured by outcome; not on first load,
  and not for what's on screen.
- **First launch of the installed app** (standalone, permission not yet asked): after 1.5 s a card offers
  system notifications, with Not now / Turn on. It can't open the system dialog by itself, since browsers
  (iOS above all) allow that only from a tap, so Turn on is that tap. Asked once per device.

## iOS / Android
- iPhone/iPad: Web Push only reaches web apps added to the Home Screen, iOS/iPadOS 16.4+. Settings detects
  Safari outside standalone mode and shows the Add to Home Screen steps instead of the switch. Permission
  must be asked straight from a tap, so the button knows the on/off state before the click.
- The app badge (`navigator.setAppBadge`) shows waiting + unseen finished items, set by the page and by
  each push.
- Android Chrome and desktop browsers work in a normal tab or the installed PWA.
- Tapping a notification focuses an open window and routes it by hash (`#c=…`, `#code=…`, `#image`), or
  opens one.

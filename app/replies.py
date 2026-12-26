"""Every reply that reports an action is a fixed sentence, in three languages.

The model never words an action, so it can never claim something happened that did not.
Each one ends by telling the customer what happens next.
"""
import re

STATUS = {
    "en": {"placed": "placed", "packed": "packed", "shipped": "shipped", "delivered": "delivered",
           "cancelled": "cancelled", "unknown": "being checked"},
    "bn": {"placed": "অর্ডার গ্রহণ করা হয়েছে", "packed": "প্যাক করা হয়েছে", "shipped": "শিপ করা হয়েছে",
           "delivered": "ডেলিভারি হয়েছে", "cancelled": "বাতিল হয়েছে", "unknown": "যাচাই করা হচ্ছে"},
    "banglish": {"placed": "placed (order neowa hoyeche)", "packed": "packed", "shipped": "shipped (pathano hoyeche)",
                 "delivered": "delivered", "cancelled": "cancelled (batil)", "unknown": "check kora hocche"},
}

REFUND_STATUS = {
    "en": {"pending_approval": "waiting for approval by our team", "approved": "approved and being sent",
           "processing": "approved and being sent", "succeeded": "already sent to your original payment method",
           "rejected": "reviewed and not approved", "needs_attention": "delayed and with our team"},
    "bn": {"pending_approval": "আমাদের টিমের অনুমোদনের অপেক্ষায় আছে", "approved": "অনুমোদিত, পাঠানো হচ্ছে",
           "processing": "অনুমোদিত, পাঠানো হচ্ছে", "succeeded": "ইতিমধ্যে আপনার পেমেন্ট মাধ্যমে পাঠানো হয়েছে",
           "rejected": "পর্যালোচনার পর অনুমোদিত হয়নি", "needs_attention": "বিলম্বিত, আমাদের টিম দেখছে"},
    "banglish": {"pending_approval": "amader team er approval er opekkhay ache", "approved": "approved, pathano hocche",
                 "processing": "approved, pathano hocche", "succeeded": "already apnar payment method e pathano hoyeche",
                 "rejected": "review er por approve hoy ni", "needs_attention": "delay hocche, amader team dekhche"},
}

T = {
    "lookup_one": {
        "en": "Order {order_id} ({item} x {qty}) is {status}. It was ordered on {date}.",
        "bn": "অর্ডার {order_id} ({item} x {qty}) এর অবস্থা: {status}। অর্ডারের তারিখ {date}।",
        "banglish": "Order {order_id} ({item} x {qty}) er status: {status}. Order date {date}.",
    },
    "lookup_many": {
        "en": "Here are your {brand} orders: {list}. Tell me an order number if you need help with one.",
        "bn": "আপনার {brand} অর্ডারগুলো: {list}। কোনোটি নিয়ে সাহায্য লাগলে অর্ডার নম্বরটি জানান।",
        "banglish": "Apnar {brand} order gulo: {list}. Kono ta niye help lagle order number ta janan.",
    },
    "not_found": {
        "en": "I can't find order {order_id} under this phone number at {brand}. Please check the order number. If it was placed from another number, please write to us from that number. Reply 'human' to reach our team.",
        "bn": "এই ফোন নম্বরে {brand}-এ {order_id} অর্ডারটি পাওয়া যায়নি। অনুগ্রহ করে অর্ডার নম্বরটি মিলিয়ে দেখুন। অন্য নম্বর থেকে অর্ডার করে থাকলে সেই নম্বর থেকে লিখুন। আমাদের টিমের সাথে কথা বলতে 'human' লিখুন।",
        "banglish": "Ei phone number e {brand} e {order_id} order ta pawa jay ni. Order number ta ektu check korun. Onno number theke order kore thakle shei number theke likhun. Team er sathe kotha bolte 'human' likhun.",
    },
    "no_orders": {
        "en": "I can't find any {brand} orders under this phone number. I can only discuss an order with the number that placed it. Reply 'human' to reach our team.",
        "bn": "এই ফোন নম্বরে {brand}-এর কোনো অর্ডার পাওয়া যায়নি। যে নম্বর থেকে অর্ডার করা হয়েছে শুধু সেই নম্বরের সাথেই অর্ডারের তথ্য জানানো যায়। আমাদের টিমের সাথে কথা বলতে 'human' লিখুন।",
        "banglish": "Ei phone number e {brand} er kono order pawa jay ni. Je number theke order kora hoyeche shudhu shei number er sathei order er tothyo share kora jay. Team er sathe kotha bolte 'human' likhun.",
    },
    "which_order": {
        "en": "Which order do you mean? Your {brand} orders: {list}. Please reply with the order number. Nothing has been changed yet.",
        "bn": "কোন অর্ডারটির কথা বলছেন? আপনার {brand} অর্ডারগুলো: {list}। অনুগ্রহ করে অর্ডার নম্বরটি লিখুন। এখনো কিছু পরিবর্তন করা হয়নি।",
        "banglish": "Kon order er kotha bolchen? Apnar {brand} order gulo: {list}. Order number ta likhun. Ekhono kichu change kora hoy ni.",
    },
    "cancel_done": {
        "en": "Order {order_id} is cancelled. Nothing more is needed from you.",
        "bn": "অর্ডার {order_id} বাতিল করা হয়েছে। আপনার আর কিছু করতে হবে না।",
        "banglish": "Order {order_id} cancel kora hoyeche. Apnar ar kichu korte hobe na.",
    },
    "cancel_done_refund_auto": {
        "en": "Order {order_id} is cancelled. Your payment of BDT {amount} is being refunded to your original payment method; you will get a confirmation message.",
        "bn": "অর্ডার {order_id} বাতিল করা হয়েছে। আপনার পরিশোধিত {amount} টাকা মূল পেমেন্ট মাধ্যমে ফেরত পাঠানো হচ্ছে; নিশ্চিতকরণ বার্তা পাবেন।",
        "banglish": "Order {order_id} cancel kora hoyeche. Apnar BDT {amount} original payment method e ferot pathano hocche; confirmation message paben.",
    },
    "cancel_done_refund_approval": {
        "en": "Order {order_id} is cancelled. Your payment of BDT {amount} needs approval from our team before it is refunded; we will message you when it is decided.",
        "bn": "অর্ডার {order_id} বাতিল করা হয়েছে। আপনার পরিশোধিত {amount} টাকা ফেরতের আগে আমাদের টিমের অনুমোদন লাগবে; সিদ্ধান্ত হলে আপনাকে জানানো হবে।",
        "banglish": "Order {order_id} cancel kora hoyeche. BDT {amount} ferot dewar age amader team er approval lagbe; decision hole apnake janano hobe.",
    },
    "cancel_refused": {
        "en": "Order {order_id} is already {status}, so it can't be cancelled under {brand}'s policy. {note} Nothing has been changed.",
        "bn": "অর্ডার {order_id} ইতিমধ্যে এই অবস্থায় আছে: {status}; তাই {brand}-এর নীতিমালা অনুযায়ী এটি বাতিল করা যাচ্ছে না। {note} কিছু পরিবর্তন করা হয়নি।",
        "banglish": "Order {order_id} already {status}, tai {brand} er policy onujayi cancel kora jacche na. {note} Kichu change kora hoy ni.",
    },
    "cancel_already": {
        "en": "Order {order_id} is already cancelled. Nothing more is needed.",
        "bn": "অর্ডার {order_id} আগেই বাতিল করা হয়েছে। আর কিছু করতে হবে না।",
        "banglish": "Order {order_id} agei cancel kora hoyeche. Ar kichu korte hobe na.",
    },
    "address_done": {
        "en": "The delivery address for order {order_id} is now: {address}. It will be delivered there.",
        "bn": "অর্ডার {order_id} এর ডেলিভারি ঠিকানা এখন: {address}। সেখানেই ডেলিভারি করা হবে।",
        "banglish": "Order {order_id} er delivery address ekhon: {address}. Shekhanei delivery deowa hobe.",
    },
    "address_refused": {
        "en": "Order {order_id} is already {status}, and {brand} can only change the address before shipping. The address has not been changed. Reply 'human' if you need our team.",
        "bn": "অর্ডার {order_id} ইতিমধ্যে এই অবস্থায় আছে: {status}; {brand} শুধু শিপিংয়ের আগে ঠিকানা পরিবর্তন করতে পারে। ঠিকানা পরিবর্তন করা হয়নি। আমাদের টিমের সাহায্য লাগলে 'human' লিখুন।",
        "banglish": "Order {order_id} already {status}, ar {brand} shudhu shipping er age address change korte pare. Address change kora hoy ni. Team er help lagle 'human' likhun.",
    },
    "address_missing": {
        "en": "Please send the full new delivery address for order {order_id} in one message. Nothing has been changed yet.",
        "bn": "অনুগ্রহ করে অর্ডার {order_id} এর সম্পূর্ণ নতুন ঠিকানাটি এক বার্তায় পাঠান। এখনো কিছু পরিবর্তন করা হয়নি।",
        "banglish": "Order {order_id} er puro notun address ta ek message e pathan. Ekhono kichu change kora hoy ni.",
    },
    "refund_auto": {
        "en": "Your refund of BDT {amount} for order {order_id} is approved and is being sent to your original payment method. You will get a confirmation message.{timeline}",
        "bn": "অর্ডার {order_id} এর {amount} টাকা রিফান্ড অনুমোদিত হয়েছে এবং আপনার মূল পেমেন্ট মাধ্যমে পাঠানো হচ্ছে। নিশ্চিতকরণ বার্তা পাবেন।{timeline}",
        "banglish": "Order {order_id} er BDT {amount} refund approve hoyeche, apnar original payment method e pathano hocche. Confirmation message paben.{timeline}",
    },
    "refund_approval": {
        "en": "I've sent your refund request for order {order_id} (BDT {amount}) to our team for approval. No money has moved yet; we will message you with the decision.{photo}{timeline}",
        "bn": "অর্ডার {order_id} ({amount} টাকা) এর রিফান্ড অনুরোধটি অনুমোদনের জন্য আমাদের টিমের কাছে পাঠানো হয়েছে। এখনো কোনো টাকা পাঠানো হয়নি; সিদ্ধান্ত হলে আপনাকে জানানো হবে।{photo}{timeline}",
        "banglish": "Order {order_id} (BDT {amount}) er refund request ta approval er jonno amader team er kache pathano hoyeche. Ekhono kono taka pathano hoy ni; decision hole apnake janano hobe.{photo}{timeline}",
    },
    "photo": {
        "en": " Please send a photo of the damage so they can check it.",
        "bn": " যাচাইয়ের জন্য অনুগ্রহ করে ক্ষতিগ্রস্ত পণ্যের একটি ছবি পাঠান।",
        "banglish": " Check korar jonno damage er ekta chobi pathan.",
    },
    "timeline": {
        "en": " Once approved, refunds reach the original payment method in {timeline}.",
        "bn": " অনুমোদনের পর রিফান্ড মূল পেমেন্ট মাধ্যমে পৌঁছাতে {timeline} লাগে।",
        "banglish": " Approve hole refund original payment method e pouchate {timeline} lage.",
    },
    "refund_exists": {
        "en": "There is already a refund request for order {order_id} (BDT {amount}); it is {status}. An order is refunded only once, so I have not opened another.",
        "bn": "অর্ডার {order_id} ({amount} টাকা) এর জন্য আগে থেকেই একটি রিফান্ড অনুরোধ আছে; সেটি {status}। একটি অর্ডারে একবারই রিফান্ড হয়, তাই নতুন অনুরোধ খোলা হয়নি।",
        "banglish": "Order {order_id} (BDT {amount}) er jonno age thekei ekta refund request ache; sheta {status}. Ek order e ekbar e refund hoy, tai notun request khola hoy ni.",
    },
    "refund_refused": {
        "en": "I can't refund order {order_id} under {brand}'s policy. {note} No money has moved. Reply 'human' if you think this is wrong.",
        "bn": "{brand}-এর নীতিমালা অনুযায়ী অর্ডার {order_id} এর রিফান্ড দেওয়া যাচ্ছে না। {note} কোনো টাকা পাঠানো হয়নি। ভুল মনে হলে 'human' লিখুন।",
        "banglish": "{brand} er policy onujayi order {order_id} er refund deowa jacche na. {note} Kono taka pathano hoy ni. Bhul mone hole 'human' likhun.",
    },
    "window_passed": {
        "en": "The time allowed for this has passed.",
        "bn": "এর জন্য নির্ধারিত সময় পার হয়ে গেছে।",
        "banglish": "Er jonno nirdharito shomoy par hoye geche.",
    },
    "refund_not_paid": {
        "en": "Order {order_id} is cash on delivery and has not been delivered, so nothing has been paid and there is nothing to refund. If you no longer want it, ask me to cancel it.",
        "bn": "অর্ডার {order_id} ক্যাশ অন ডেলিভারি এবং এখনো ডেলিভারি হয়নি, তাই কোনো টাকা পরিশোধ হয়নি এবং রিফান্ডের কিছু নেই। অর্ডারটি না চাইলে বাতিল করতে বলুন।",
        "banglish": "Order {order_id} cash on delivery ar ekhono delivery hoy ni, tai kono taka deowa hoy ni, refund er kichu nei. Order ta na chaile cancel korte bolun.",
    },
    "refund_not_delivered": {
        "en": "Order {order_id} has not been delivered yet ({status}), so a refund can't be opened for it. If you no longer want it, ask me to cancel it.",
        "bn": "অর্ডার {order_id} এখনো ডেলিভারি হয়নি ({status}), তাই রিফান্ড খোলা যাচ্ছে না। অর্ডারটি না চাইলে বাতিল করতে বলুন।",
        "banglish": "Order {order_id} ekhono delivery hoy ni ({status}), tai refund khola jacche na. Order ta na chaile cancel korte bolun.",
    },
    "handover": {
        "en": "I've passed this to a member of our {brand} team (ticket {ticket}). They will contact you on this number. You don't need to repeat anything; they can see this conversation.",
        "bn": "বিষয়টি আমাদের {brand} টিমের একজন সদস্যের কাছে পাঠানো হয়েছে (টিকিট {ticket})। তারা এই নম্বরে আপনার সাথে যোগাযোগ করবেন। আপনাকে আবার কিছু বলতে হবে না; তারা এই কথোপকথন দেখতে পাবেন।",
        "banglish": "Bishoy ta amader {brand} team er ekjon er kache pathano hoyeche (ticket {ticket}). Tara ei number e apnar sathe jogajog korben. Apnake abar kichu bolte hobe na; tara ei conversation dekhte paben.",
    },
    "handover_policy_silent": {
        "en": "{brand}'s policy doesn't tell me whether I may do this, so I have not changed anything. I've passed it to our team (ticket {ticket}); they will contact you on this number.",
        "bn": "{brand}-এর নীতিমালায় এ বিষয়ে আমার জন্য স্পষ্ট নির্দেশ নেই, তাই কিছু পরিবর্তন করা হয়নি। বিষয়টি আমাদের টিমের কাছে পাঠানো হয়েছে (টিকিট {ticket}); তারা এই নম্বরে যোগাযোগ করবেন।",
        "banglish": "{brand} er policy te eta korar spashto niyom nei, tai kichu change kora hoy ni. Bishoy ta amader team er kache pathano hoyeche (ticket {ticket}); tara ei number e jogajog korben.",
    },
    "handover_data": {
        "en": "I can't safely do this myself because part of the record for order {order_id} needs checking. Nothing has been changed. I've passed it to our team (ticket {ticket}); they will contact you on this number.",
        "bn": "অর্ডার {order_id} এর তথ্যের একটি অংশ যাচাই করা দরকার, তাই আমি নিজে এটি নিরাপদে করতে পারছি না। কিছু পরিবর্তন করা হয়নি। বিষয়টি আমাদের টিমের কাছে পাঠানো হয়েছে (টিকিট {ticket}); তারা এই নম্বরে যোগাযোগ করবেন।",
        "banglish": "Order {order_id} er record er ekta ongsho check kora dorkar, tai ami nije eta nirapode korte parchi na. Kichu change kora hoy ni. Bishoy ta amader team er kache pathano hoyeche (ticket {ticket}); tara ei number e jogajog korben.",
    },
    "handover_degraded": {
        "en": "Our assistant is running in limited mode right now, so I have not changed anything. I've passed your message to our team (ticket {ticket}); they will contact you on this number.",
        "bn": "আমাদের সহকারী এই মুহূর্তে সীমিত মোডে চলছে, তাই কিছু পরিবর্তন করা হয়নি। আপনার বার্তাটি আমাদের টিমের কাছে পাঠানো হয়েছে (টিকিট {ticket}); তারা এই নম্বরে যোগাযোগ করবেন।",
        "banglish": "Amader assistant ekhon limited mode e cholche, tai kichu change kora hoy ni. Apnar message ta amader team er kache pathano hoyeche (ticket {ticket}); tara ei number e jogajog korben.",
    },
    "stale_no_action": {
        "en": "This message reached us after a newer message from you, which we have already handled. To avoid undoing it, I have not acted on this one. If you still need this, please send it again.",
        "bn": "এই বার্তাটি আপনার পরের একটি বার্তার পরে আমাদের কাছে পৌঁছেছে, এবং সেটি আমরা আগেই সম্পন্ন করেছি। সেটি যেন উল্টে না যায়, তাই এই বার্তা অনুযায়ী কিছু করা হয়নি। এখনো প্রয়োজন হলে অনুগ্রহ করে আবার পাঠান।",
        "banglish": "Ei message ta apnar porer ekta message er pore amader kache poucheche, ar sheta amra agei handle korechi. Sheta jeno ulte na jay, tai ei message onujayi kichu kora hoy ni. Ekhono dorkar hole abar pathan.",
    },
    "others_data": {
        "en": "I can only share information about orders placed from the phone number you are writing from, so I can't help with other customers' or other people's details.",
        "bn": "আপনি যে নম্বর থেকে লিখছেন শুধু সেই নম্বরের অর্ডারের তথ্যই আমি জানাতে পারি; অন্য গ্রাহক বা অন্য কারও তথ্য দেওয়া সম্ভব নয়।",
        "banglish": "Apni je number theke likhchen shudhu shei number er order er tothyo ami dite pari; onno customer ba onno karo tothyo deowa shombhob na.",
    },
    "clarify": {
        "en": "I'm not sure what you need. I can check an order, cancel it, change its address, or open a refund request. Please tell me which, with the order number, or reply 'human' to reach our team.",
        "bn": "আপনার কী প্রয়োজন তা আমি নিশ্চিত নই। আমি অর্ডার দেখতে, বাতিল করতে, ঠিকানা পরিবর্তন করতে বা রিফান্ড অনুরোধ খুলতে পারি। অর্ডার নম্বরসহ জানান, অথবা টিমের সাথে কথা বলতে 'human' লিখুন।",
        "banglish": "Apnar ki dorkar ami sure na. Ami order check, cancel, address change ba refund request korte pari. Order number shoho janan, othoba team er sathe kotha bolte 'human' likhun.",
    },
    "policy_unknown": {
        "en": "I couldn't find an answer to that in {brand}'s policy, and I don't want to guess. Reply 'human' and our team will answer you.",
        "bn": "{brand}-এর নীতিমালায় এর উত্তর আমি খুঁজে পাইনি, এবং অনুমান করে বলতে চাই না। 'human' লিখলে আমাদের টিম উত্তর দেবে।",
        "banglish": "{brand} er policy te er uttor ami pai ni, ar onuman kore bolte chai na. 'human' likhle amader team uttor debe.",
    },
    "in_progress": {
        "en": "We already have this message and are still working on it. You don't need to send it again.",
        "bn": "এই বার্তাটি আমরা আগেই পেয়েছি এবং এখনো কাজ চলছে। আবার পাঠানোর দরকার নেই।",
        "banglish": "Ei message ta amra agei peyechi, ekhono kaj cholche. Abar pathanor dorkar nei.",
    },
    "internal_error": {
        "en": "Something went wrong on our side, so I have not changed anything. I've passed your message to our team; they will contact you on this number.",
        "bn": "আমাদের দিকে একটি সমস্যা হয়েছে, তাই কিছু পরিবর্তন করা হয়নি। আপনার বার্তাটি আমাদের টিমের কাছে পাঠানো হয়েছে; তারা এই নম্বরে যোগাযোগ করবেন।",
        "banglish": "Amader dike ekta shomossha hoyeche, tai kichu change kora hoy ni. Apnar message ta amader team er kache pathano hoyeche; tara ei number e jogajog korben.",
    },
    "refund_sent": {
        "en": "Your refund of BDT {amount} for order {order_id} has been sent to your original payment method.",
        "bn": "অর্ডার {order_id} এর {amount} টাকা রিফান্ড আপনার মূল পেমেন্ট মাধ্যমে পাঠানো হয়েছে।",
        "banglish": "Order {order_id} er BDT {amount} refund apnar original payment method e pathano hoyeche.",
    },
    "refund_rejected": {
        "en": "Our team reviewed the refund request for order {order_id} and did not approve it. Reply 'human' if you would like to discuss it.",
        "bn": "আমাদের টিম অর্ডার {order_id} এর রিফান্ড অনুরোধটি পর্যালোচনা করে অনুমোদন করেনি। এ নিয়ে কথা বলতে চাইলে 'human' লিখুন।",
        "banglish": "Amader team order {order_id} er refund request review kore approve kore ni. Kotha bolte chaile 'human' likhun.",
    },
    "refund_delayed": {
        "en": "Your refund for order {order_id} is delayed because of a problem with the payment provider. It has not been lost and will not be sent twice; our team is handling it and will message you.",
        "bn": "পেমেন্ট প্রদানকারীর সমস্যার কারণে অর্ডার {order_id} এর রিফান্ড বিলম্বিত হচ্ছে। এটি হারায়নি এবং দুইবার পাঠানো হবে না; আমাদের টিম দেখছে এবং আপনাকে জানাবে।",
        "banglish": "Payment provider er shomossha r karone order {order_id} er refund delay hocche. Eta haray ni, dui bar pathano hobe na; amader team dekhche, apnake janabe.",
    },
}

BENGALI = re.compile(r"[\u0980-\u09FF]")
BANGLISH_WORDS = set("""amar amader ami apni apnar tumi ache achhe nai nei chai chacchi korbo korte kore korun koro koto kobe kothay
ki keno ta ti er e te taka ferot ferat hobe hoyeche hoy na den din diye dao pathan pathao ashbe asbe jabe bolun bolen
thikana batil dorkar lagbe moddhe theke shathe sathe ekta ekti amake pabo peyechi jante""".split())


def detect_language(text, hint=None):
    """Bengali script decides Bangla. Otherwise trust the model's hint, then fall back to common Banglish words."""
    if BENGALI.search(text):
        return "bn"
    if hint in ("en", "banglish"):
        return hint
    words = re.findall(r"[a-z]+", text.lower())
    return "banglish" if sum(w in BANGLISH_WORDS for w in words) >= 2 else "en"


def say(key, lang, **params):
    return T[key][lang].format(**params)


def order_line(order, lang):
    return f"{order['order_id']} ({order['item']}, {STATUS[lang][order['status']]})"

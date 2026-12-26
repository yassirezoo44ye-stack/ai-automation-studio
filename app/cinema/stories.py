"""Original stories written for Flow, ready to become a film without an AI writer.

Each scene is (title, what is seen, light, narration, speaker, line, acting).
The Arabic is plain Modern Standard Arabic because Flow's voice reads that best.
"""
from __future__ import annotations

from typing import Any

from app.cinema.voices import PRESETS

SECONDS_PER_SCENE = 11

_Scene = tuple[str, str, str, str, str, str, str]


def _who(name: str, role: str, gender: str, age: str, looks: str, outfit: str, *palette: str) -> dict[str, Any]:
    return {"name": name, "role": role, "gender": gender, "age": age, "appearance": looks, "outfit": outfit,
            "palette": list(palette)}


_STORIES: list[dict[str, Any]] = [
    {
        "id": "last-light", "mode": "cinematic", "genre": "suspense", "title": "ضوء المنارة",
        "logline": "حارسة منارة وحيدة ترى إشارة من قارب اختفى قبل عشرين عامًا.",
        "cast": [
            _who("مريم", "lead", "female", "adult", "tired green eyes, long black braid", "navy wool coat, grey scarf",
                 "#23345f", "#9aa3ad", "#e0b04a"),
            _who("سالم", "support", "male", "elder", "white beard, deep wrinkles, kind eyes", "brown fisherman's jacket",
                 "#6b4a32", "#c9b48a", "#e8e0cf"),
        ],
        "scenes": [
            ("ليلة عاصفة", "منارة قديمة على صخرة وسط بحر هائج", "night",
             "منذ عشرين عامًا، لم تنطفئ هذه المنارة ليلة واحدة.", "", "",
             "Mariam climbs the last steps slowly, one hand on the cold wall. She stops at the lamp, listens to the wind, and rubs her tired eyes before she looks out to sea."),
            ("الإشارة", "ضوء صغير يومض من قارب بعيد في البحر", "night",
             "وفجأة، ومض ضوء صغير وسط الأمواج.", "مريم", "ثلاث ومضات، ثم صمت. هذه إشارة أبي.",
             "Her eyes catch something first; her head follows. She leans to the glass and holds her breath. Her lips count the flashes. On the last word her hand rises to her mouth."),
            ("على الميناء", "مريم وسالم في ميناء صغير، وقارب مربوط قرب المنارة", "night",
             "", "سالم", "يا ابنتي، البحر لا يعيد من أخذهم.",
             "Salem blocks the way with an open palm, not with force. He looks down before he speaks, swallows, then meets her eyes. She shakes her head once and steps past him."),
            ("إلى الموج", "قارب خشبي يشق الأمواج نحو الضوء", "night",
             "لم تنتظر الصباح. دفعت قاربها نحو الضوء.", "", "",
             "She pulls the oars with her whole back, teeth set, water on her face. She glances over her shoulder at the light, then pulls harder. Her breath is fast and visible."),
            ("القارب الفارغ", "قارب قديم فارغ في البحر وفيه فانوس مضيء", "night",
             "وصلت إلى القارب، فوجدته فارغًا إلا من فانوس.", "مريم", "من أشعل هذا الفانوس؟",
             "She freezes with one hand on the old boat. Only her eyes move, searching corner to corner. She reaches for the lantern slowly and pulls back when it flickers."),
            ("الرسالة", "رسالة قديمة بجانب الفانوس على متن القارب", "dawn",
             "تحت الفانوس، كانت رسالة بخط أبيها.", "مريم", "كتب لي: إن رأيت الضوء، فعودي إلى البيت.",
             "Her fingers shake as she unfolds the paper. She reads silently first; her chin trembles. She speaks the line quietly, stops halfway to breathe, and presses the letter to her chest."),
            ("خلفها", "المنارة مضيئة في الأفق والبحر يهدأ", "dawn",
             "التفتت خلفها، فرأت سالمًا يلوح من أعلى المنارة.", "سالم", "أنا أشعلته كل عام، كي لا تفقدي الأمل.",
             "Salem lifts his arm, tired, and waves once. His smile appears late and is not steady. Mariam laughs and cries at the same time, wiping her cheek with the back of her hand."),
            ("الصباح", "مريم وسالم أمام البحر والمنارة وقت الشروق", "golden",
             "ومنذ ذلك الصباح، صار للمنارة حارسان.", "", "",
             "They sit side by side with cups of tea. She rests her head on his shoulder. Both watch the water; he taps his cup twice, and she smiles without looking at him."),
        ],
    },
    {
        "id": "pearl", "mode": "cinematic", "genre": "adventure", "title": "لؤلؤة الجد",
        "logline": "فتى من قرية بحرية يغوص بحثًا عن لؤلؤة ليعيد قارب جده.",
        "cast": [
            _who("راشد", "lead", "male", "child", "bright brown eyes, short curly hair, sun-tanned", "white cotton shirt, rolled trousers",
                 "#ece8de", "#3f7f93", "#d9b36c"),
            _who("الجد حمد", "mentor", "male", "elder", "short white beard, strong hands", "faded white robe, checked headscarf",
                 "#e6e0d2", "#b5413a", "#f3efe4"),
        ],
        "scenes": [
            ("القرية", "قرية صغيرة على شاطئ البحر وقوارب راسية", "dawn",
             "في قرية على شاطئ الخليج، كان لكل قارب حكاية.", "", "",
             "Rashid runs barefoot along the sand, touching each boat as he passes. He stops at an empty place, and his smile fades. He looks at the marks left in the sand."),
            ("القارب المباع", "الجد جالس على الشاطئ ينظر إلى البحر", "day",
             "باع الجد قاربه ليدفع ثمن دواء جدته.", "الجد حمد", "القارب خشب يا بني، أما جدتك فهي عمري.",
             "The grandfather mends a torn net without looking up. His hands slow down as he speaks. He smiles with one side of his mouth, then looks at the sea a second too long."),
            ("القرار", "راشد واقف أمام البحر وقت الغروب", "golden",
             "", "راشد", "سأجد لؤلؤة، وسأعيد إليك القارب.",
             "Rashid stands very straight, fists closed at his sides. He swallows before he speaks. After the last word he nods to himself, and his shoulders drop as he breathes out."),
            ("الغوصة الأولى", "فتى يقفز من قارب صغير إلى البحر", "day",
             "غاص مرة، ومرتين، وعشر مرات، وعاد بيدين فارغتين.", "", "",
             "He breaks the surface gasping, hair over his eyes, and opens his empty hands. He slaps the water, holds the edge of the boat, rests his forehead on it, then turns back."),
            ("السر", "الجد وراشد في قارب صغير وسط البحر", "day",
             "", "الجد حمد", "لا تصارع البحر. اهدأ، وسوف يريك الطريق.",
             "The grandfather puts one hand on the boy's chest and breathes slowly to show him. Rashid copies him, eyes closed. His shoulders settle. The old man nods, very small."),
            ("في الأعماق", "أعماق البحر الهادئة وضوء الشمس يخترق الماء", "dusk",
             "هذه المرة لم يسرع. سمع نبض قلبه، ثم رأى محارة تلمع.", "", "",
             "He sinks with calm open arms. His eyes widen before his hand moves. He reaches carefully, turns the shell once, and holds it to his chest with both hands as he rises."),
            ("اللؤلؤة", "راشد يفتح محارة على ظهر القارب", "golden",
             "", "راشد", "جدي! إنها أجمل من القمر.",
             "He opens the shell with shaking thumbs and stops breathing. A laugh escapes him. He holds it up to his grandfather, bouncing on his feet. The old man covers his own eyes."),
            ("العودة", "الجد وراشد أمام قارب يعود إلى الشاطئ عند الغروب", "golden",
             "عاد القارب إلى مكانه، وعلى خشبه اسم جديد: راشد.", "", "",
             "The grandfather guides the boy's hand along the painted name. Rashid reads it twice, then hugs him hard around the waist. The old man laughs and looks out to sea."),
        ],
    },
    {
        "id": "door-seven", "mode": "cinematic", "genre": "mystery", "title": "الباب السابع",
        "logline": "ممر في فندق قديم فيه ستة أبواب، وفي منتصف الليل يظهر السابع.",
        "cast": [
            _who("ليلى", "lead", "female", "adult", "sharp dark eyes, long brown hair", "long grey coat, red gloves",
                 "#7d828c", "#a8323a", "#e9d9b0"),
            _who("الحارس", "support", "male", "elder", "thin face, silver moustache", "old burgundy uniform with brass buttons",
                 "#6d1f33", "#2c2430", "#d9a441"),
        ],
        "scenes": [
            ("الوصول", "شارع قديم في مدينة نائمة وفندق مضيء", "night",
             "وصلت ليلى إلى الفندق القديم قبل منتصف الليل بدقائق.", "", "",
             "Layla shakes the rain from her sleeves and looks up at the sign. She hesitates at the door, looks back at the empty street, then pushes it with her shoulder."),
            ("التحذير", "بهو فندق قديم، والحارس خلف مكتب خشبي أمام ليلى", "night",
             "", "الحارس", "في الممر ستة أبواب. إن رأيت السابع، فلا تفتحيه.",
             "The guard slides the key across the desk but keeps one finger on it. He does not blink. He speaks almost kindly. Layla smiles politely, then notices he is not smiling."),
            ("الممر", "ممر طويل معتم وأبواب متشابهة وفانوس", "night",
             "عدّت الأبواب وهي تمشي: أربعة، خمسة، ستة.", "ليلى", "وسبعة. لا يمكن هذا.",
             "She walks, touching each door with a fingertip. At the seventh her hand stops in the air. She turns her head slowly back along the corridor, counts again with her lips, and steps away."),
            ("الصوت", "ضوء خافت يتسرب من تحت باب قديم", "night",
             "ومن خلف الباب، جاء صوت تعرفه جيدًا.", "ليلى", "هذا صوتي أنا.",
             "She tilts her ear to the wood. Her face empties. She puts her palm flat on the door as if to feel a heartbeat, and whispers the line without moving anything but her lips."),
            ("المقبض", "يد على مقبض باب نحاسي قديم", "night",
             "كان عليها أن تعود إلى غرفتها، لكنها أدارت المقبض.", "", "",
             "She pulls off one red glove with her teeth. Her fingers close round the handle, open, then close again. She shuts her eyes and turns it in one quick movement."),
            ("الغرفة", "غرفة طفولة مضيئة بضوء ذهبي وألعاب قديمة", "golden",
             "لم تجد غرفة مخيفة، بل غرفة طفولتها كما تركتها.", "", "",
             "Her shoulders drop. She walks in slowly, turning in a full circle. She picks up a small wooden horse and her smile comes before the tears. She sits on the edge of the little bed."),
            ("الجواب", "الحارس وليلى عند الباب المفتوح", "golden",
             "", "الحارس", "السابع يظهر لمن نسي نفسه فقط.",
             "The guard stands in the doorway with his hat in his hands. He lowers his eyes, giving her time. She looks up, laughs through her nose, and wipes one cheek with her sleeve."),
            ("الصباح", "المدينة وقت الشروق والفندق خلفها", "dawn",
             "في الصباح عدّت الأبواب مرة أخرى. كانت ستة، لكنها لم تعد تخاف العدد.", "", "",
             "She leaves with the wooden horse in her pocket, one hand resting on it. She stops, looks back once at the window, nods as if to thank someone, and walks lighter than before."),
        ],
    },
    {
        "id": "roof-guardian", "mode": "action", "genre": "action", "title": "حارسة الأسطح",
        "logline": "شابة تحمي حيها من عملاق حديدي سرق ضوء المدينة.",
        "cast": [
            _who("نورة", "lead", "female", "adult", "determined hazel eyes, long black hair with a blue streak", "dark blue jacket, white wrist wraps",
                 "#23407a", "#e8e8ee", "#49b6e8"),
            _who("صدأ", "opponent", "male", "adult", "giant of rusted iron, one round orange lamp for an eye", "riveted iron plates",
                 "#8a4a2b", "#4a4e57", "#ff9d3c") | {"voice": PRESETS["man-2"]},
        ],
        "scenes": [
            ("الظلام", "مدينة بلا أضواء وأسطح متلاصقة تحت القمر", "night",
             "في ليلة واحدة، انطفأت كل أضواء المدينة.", "", "",
             "Noura crouches on the edge of a roof, wind in her hair. Her eyes move across the dark streets. She tightens the wrap on her wrist, slowly, without looking at it."),
            ("العملاق", "عملاق من حديد يمشي بين الأبراج في المدينة", "night",
             "", "صدأ", "الضوء لي وحدي.",
             "Sada turns his heavy head; the lamp in his face brightens. He closes one iron hand and dust falls from it. Each step makes his shoulders roll. He is in no hurry."),
            ("المواجهة", "نورة تقف أمام العملاق على سطح في المدينة", "night",
             "", "نورة", "أعد ما أخذت.",
             "She stands with her weight on the back foot, chin low, looking up at him. Her fingers open and close once. She speaks quietly, then slides one foot forward."),
            ("الضربة الأولى", "نورة تركض وتقفز نحو العملاق فوق شارع", "night",
             "", "نورة", "الآن!",
             "She sprints, arms pumping, plants her foot on the ledge and leaps. In the air she turns her hip and drives her fist forward. The blow lands and she rolls away on her shoulder."),
            ("السقوط", "نورة على سطح محطم والعملاق فوقها", "night",
             "", "صدأ", "صغيرة جدًا.",
             "She skids back across the roof and stops on one knee, one hand on the ground. Her chest heaves. She tries to stand, and her arm gives way. She looks at her shaking hand."),
            ("أهل الحي", "نوافذ المدينة تضيء بفوانيس صغيرة واحدة بعد أخرى", "dusk",
             "ثم أشعل طفل فانوسًا، وتبعه الحي كله.", "", "",
             "She lifts her head at a small light on her face. Her eyes go from window to window. Her breath slows. She wipes her chin with her wrist and rises, first one foot, then the other."),
            ("الضربة الأخيرة", "نورة تقفز بقبضة مضيئة نحو العملاق", "dusk",
             "", "نورة", "لسنا صغارًا معًا!",
             "She runs up the giant's falling arm, three quick steps, and jumps from his shoulder. She twists, pulls her fist back to her ear and strikes the lamp with her whole body behind it."),
            ("النور", "أضواء المدينة تعود كلها والشمس تشرق", "dawn",
             "عاد الضوء إلى المدينة، ولم يعد أحد ينام خائفًا.", "", "",
             "She sits on the roof's edge, legs hanging, holding a child's lantern in both hands. She breathes out for a long time. A small tired smile. She blows the lantern out; it is morning."),
        ],
    },
    {
        "id": "neighbours-tea", "mode": "video", "genre": "comedy", "title": "حرب الشاي",
        "logline": "جاران لا يتكلمان منذ سنوات بسبب إبريق شاي واحد.",
        "cast": [
            _who("أبو خالد", "lead", "male", "elder", "round face, thick eyebrows, grey moustache", "striped house robe, slippers",
                 "#5b7f95", "#e6d7b0", "#b5413a"),
            _who("أم سعيد", "support", "female", "elder", "lively eyes, silver hair under a scarf", "flowered dress, green shawl",
                 "#a8577e", "#3f8a63", "#f0d6a8"),
        ],
        "scenes": [
            ("الشارع", "شارع هادئ في مدينة، وأبو خالد وأم سعيد في شرفتين متقابلتين", "day",
             "في هذا الشارع جاران لم يتبادلا كلمة منذ سبع سنوات.", "", "",
             "Both step onto their balconies at the same second. They freeze, then each pretends to study the sky. He clears his throat. She waters a plastic plant with great care."),
            ("السبب", "إبريق شاي نحاسي لامع على طاولة", "day",
             "والسبب إبريق شاي.", "أبو خالد", "استعارته يومًا، وأعادته بلا غطاء!",
             "He raises one finger like a lawyer, looks left and right for witnesses, and leans in to share the secret. His eyebrows rise higher with every word. He folds his arms, proud."),
            ("الرواية الأخرى", "أم سعيد في شرفتها ومعها فنجان", "day",
             "", "أم سعيد", "كان بلا غطاء أصلًا! والشاي كان باردًا أيضًا.",
             "She speaks to the street, not to him, stirring her cup faster and faster. On the last word she taps the spoon on the rim, twice, and lifts her chin in victory."),
            ("انقطاع الماء", "الشارع وقت الظهيرة والجيران في الشرفات", "golden",
             "وذات يوم، انقطع الماء عن بيته، والضيوف على الباب.", "أبو خالد", "ضيوف، ولا يوجد شاي. يا للكارثة!",
             "He turns the tap; nothing. He shakes it, looks into it, and gets one drop in the eye. He opens the kettle and stares inside. His shoulders sink as someone knocks."),
            ("المفاجأة", "أم سعيد تمشي في الشارع حاملة إبريقًا", "golden",
             "ثم سمع طرقًا خفيفًا، ووجد إبريقًا ساخنًا أمام بابه.", "", "",
             "He opens the door a little, one eye showing. He sees the pot and looks both ways. He crouches with a hand on his knee, lifts it, and closes his eyes at the smell."),
            ("الغطاء", "إبريقا شاي متشابهان على طاولة واحدة", "golden",
             "وكان الغطاء المفقود فوقه.", "أبو خالد", "سبع سنوات، وهو عندها!",
             "He picks up the lid with two fingers as if it were a diamond. His mouth opens, closes, opens. Anger starts on his forehead and turns into a laugh he tries to swallow."),
            ("الصلح", "أبو خالد وأم سعيد على مقعد واحد في الشارع", "dusk",
             "", "أم سعيد", "وجدته أمس خلف الثلاجة. لا تسألني كيف.",
             "They sit at opposite ends of a bench. She looks straight ahead, lips pressed not to laugh. He slides one cup toward her without turning his head. She slides him the sugar."),
            ("حرب جديدة", "الشارع ليلًا وشرفتان مضاءتان بفانوس", "night",
             "وعاد السلام إلى الشارع، حتى جاء موعد السكر.", "أبو خالد", "ملعقتان؟ هذا شاي أم حلوى؟",
             "He sips, stops, and looks slowly into the cup. He turns to her with huge eyes. She keeps drinking, one eyebrow up, enjoying herself. He sips again, secretly, and likes it."),
        ],
    },
    {
        "id": "desert-robot", "mode": "anime", "genre": "science fiction", "title": "آخر بذرة",
        "logline": "آلي صغير يمشي في صحراء بعيدة ليزرع آخر بذرة على الأرض.",
        "cast": [
            _who("بذور", "lead", "male", "robot", "small round robot, two soft blue lights for eyes, scratched shell", "canvas backpack with a glass tube",
                 "#4fb4e8", "#c98a3a", "#dfe6ea"),
            _who("هند", "support", "female", "child", "big curious eyes, dusty face, two short braids", "patched yellow raincoat",
                 "#e8b83a", "#4f8f6a", "#c8563a"),
        ],
        "scenes": [
            ("الصحراء", "صحراء واسعة ونخلة ميتة وحيدة", "dusk",
             "بعد مئة عام بلا مطر، نسي الناس لون العشب.", "", "",
             "The little robot trudges up a dune, slipping back one step for every two. He stops, taps the sand from his foot, checks the glass tube on his back, and goes on."),
            ("المهمة", "آلي صغير يحمل أنبوبًا زجاجيًا فيه بذرة", "dusk",
             "", "بذور", "معي بذرة واحدة. لا يجوز أن أخطئ.",
             "He holds the tube close to his lights. His head tilts one way, then the other. He speaks softly to the seed as if it could hear, and tucks it away with both hands."),
            ("اللقاء", "هند تقف مع بذور قرب نخلة ميتة في الصحراء", "golden",
             "عند بئر جافة، وجد طفلة تنتظر المطر.", "هند", "هل أنت لعبة؟",
             "Hind circles him with her hands behind her back, bending to look at his face. She pokes his shell with one finger and jumps back. His eyes blink. She giggles."),
            ("الطريق معًا", "بذور وهند يمشيان فوق الكثبان", "golden",
             "ومشيا معًا نحو المكان الذي كان فيه نهر.", "هند", "جدتي قالت إن الشجر يغني.",
             "She walks backwards in front of him so she can talk. She waves her arms like branches. He tries to copy her and nearly falls. She catches his hand and does not let go."),
            ("العاصفة", "عاصفة رملية تقترب فوق الصحراء", "dusk",
             "", "بذور", "اختبئي خلفي. أنا لا أتألم.",
             "He steps in front of her and spreads his short arms. The wind pushes him back; his feet dig in. His lights flicker. He turns his head a little to check that she is safe."),
            ("البطارية", "الآلي ساكن في الرمل وعيناه خافتتان", "night",
             "نفدت طاقته، ولم يبقَ إلا ما يكفي لحفر حفرة صغيرة.", "بذور", "ازرعيها أنت، ففي يديك دفء.",
             "He sits down heavily. One light goes out. Slowly he unscrews the tube and holds it up to her; his arm shakes and stops halfway. She takes his whole hand, not only the seed."),
            ("المطر", "المطر يهطل فوق الصحراء والطفلة ترفع يديها", "night",
             "بكت هند فوق البذرة. وفي تلك الليلة، بكت السماء أيضًا.", "", "",
             "She pats the sand flat with both palms and rests her cheek on the robot's shell. A drop lands on her nose. She looks up, mouth open, and slowly raises both hands."),
            ("الشجرة", "هند وبذور تحت شجرة خضراء كبيرة وسط الصحراء وقت الشروق", "dawn",
             "كبرت الشجرة، وتحتها آلي صغير فتح عينيه من جديد.", "هند", "أهلًا بك. اسمع، إنها تغني.",
             "A light flickers on, then the second. He looks at his hands, then up at the leaves. Hind, older now, sits beside him and puts one finger on her lips. He listens, perfectly still."),
        ],
    },
]


def catalogue() -> list[dict[str, Any]]:
    return [{"id": s["id"], "title": s["title"], "logline": s["logline"], "mode": s["mode"], "genre": s["genre"],
             "scenes": len(s["scenes"]), "seconds": len(s["scenes"]) * SECONDS_PER_SCENE} for s in _STORIES]


def get(story_id: str) -> dict[str, Any] | None:
    """The story as a script (the shape the script writer returns), with its mode and length."""
    story = next((s for s in _STORIES if s["id"] == story_id), None)
    if story is None:
        return None
    return {
        "mode": story["mode"], "seconds": len(story["scenes"]) * SECONDS_PER_SCENE, "idea": story["logline"],
        "script": {
            "title": story["title"], "logline": story["logline"], "characters": [dict(c) for c in story["cast"]],
            "scenes": [{
                "title": title, "description": seen, "lighting": light, "narration": narration,
                "dialogue": [{"character": who, "line": line}] if line else [], "mood": story["genre"], "acting": acting,
            } for title, seen, light, narration, who, line, acting in story["scenes"]],
        },
    }

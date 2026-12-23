"""What the manuals call the things that worried people describe in their own words.

"Grandma is slurring her words" finds pages about the word "grandma"; the pages that help are called "Stroke". A question
about health is compared by meaning with the descriptions here (meaning.py), and the subject of the nearest one is looked up
as well. It is a way to find pages, never a diagnosis, and the page says so.

One subject to a line: what to look up, a colon, and how people put it, with " / " between; a line that starts with " / " goes on
with the one before. To look up means: words that are
the title of a page, or are used in one. After any change run ask/eval/look.py (ask/README.md).
"""
import re

PEOPLE = """
stroke: One side of the face droops / Speech is slurred or makes no sense / Suddenly one arm or leg is weak
    / Grandma talks funny and her mouth hangs down on one side
heart attack: Tight, heavy feeling in the chest / Chest pressure going into the arm or jaw / Dad is sweating, grey and holding his chest
cardiac arrest CPR: He collapsed and is not breathing / No pulse and he does not answer / Her heart has stopped, what do I do
unconscious person recovery position: She passed out and will not wake up / He is breathing but does not answer
fainting: She went pale and fainted / I nearly black out when I stand up
seizures: He is shaking all over and his eyes rolled back / She fell down jerking and foaming at the mouth / He is having a fit
    / He is stiff and shaking on the floor
shock circulation first aid: Cold sweaty skin and a weak fast pulse after an accident
    / He went grey and clammy after losing a lot of blood
bleeding control: Blood is pouring out and will not stop / Blood is spurting from his arm / How do I stop heavy bleeding
gunshot wound: He has been shot / The gun went off and hit him
impaled object: A knife, a stake or a rod is still stuck in him
chest wound pneumothorax: There is a hole in his chest that sucks and bubbles / Stabbed in the ribs and he cannot get air
cuts and puncture wounds: I cut myself with a knife / Sliced my hand open on glass or metal / The axe or saw went into his leg
    / A nail went through my foot / Wire tore my arm open
wound infection: The cut is red, hot and has pus / A red line is going up my arm from the wound
tetanus: I stepped on a rusty nail / His jaw is locked and the muscles are stiff after a cut
amputated finger: The saw took off his fingers / The machine cut off her fingertip
hand injury: His hand was caught in a machine, chain, belt or press / I hit my thumb with a hammer / The door slammed on her fingers
    / His sleeve was pulled into the pump / My finger got caught in the log splitter
crush injury: He is pinned under a car, tractor or log / A tree or a branch fell on someone / A wall or a trench fell in on him
    / The jack slipped and it came down on my foot / A bull or a pig has him pinned / He was buried up to his chest in grain or earth
    / I dropped a heavy thing on my foot / A car rolled over his foot
scalp wound: Her hair was pulled into a machine / The top of his head is cut open
facial injury: Something broke and flew into my face / He was hit in the mouth, nose or cheek / The tyre blew up in my face
    / A dog or a chicken went for the child's face
broken nose: My nose is bent and bleeding after a knock
nosebleed: My nose will not stop bleeding
head injury: He hit his head and is acting strange / Something fell on his head / She banged her head and keeps being sick
    / Old person fell and hit their head
spinal injury: He fell from a roof, tree, mast or ladder and cannot move / He fell on his back and cannot feel his legs
    / She hurt her neck in a car crash or diving / Landed on my back off the roof
broken leg fracture splint: His leg is bent the wrong way / I heard a crack and cannot stand on it / The horse fell on his leg
    / A log rolled onto his leg
broken arm wrist fracture: She fell on her hand and the wrist looks crooked / I came off my bike and cannot lift my arm
broken finger toe: I think my finger is broken / I stubbed my toe and it is blue and crooked
hip fracture: Gran fell and cannot get up, her hip looks wrong / Old person slipped and one leg is shorter and turned out
rib fracture: It hurts to breathe after a fall or a kick / I think I cracked my ribs / Car crash, he breathes oddly and his chest hurts
abdominal trauma: A cow or a horse kicked him in the belly / The handlebar went into his stomach and it is hard
dislocated shoulder: My shoulder popped out / His shoulder looks square and he cannot move the arm
sprained ankle: I twisted my ankle and it is swollen / My ankle rolled and is the size of a ball
knee injury: My knee gave way and swelled up / My knee clicks and will not straighten
arthritis: My knees or fingers ache and are stiff every morning
back pain: My back went when I lifted something / I cannot straighten up
friction burn abrasion: The rope ran through my hands and took the skin off / I slid along the road and scraped my skin
strangulation: The rope was round his neck / A scarf was caught and pulled tight on her throat
burns: Boiling water or hot oil went over my arm / Her sleeve caught fire at the campfire / The stove burned his hand
    / Hot wax or tar got on the skin / Steam from the radiator went over my hands / Petrol or gas flashed up in my face
electrical injury: He touched a live wire and cannot let go / I got a shock from the socket, solar panel or generator
lightning injury: Lightning hit near us and he does not answer
chemical burn: Lye, acid or cleaner got on my skin / Battery acid ran down my hands / Wet cement burned my knees
    / Weedkiller got on my legs / Lime, mortar or cement got inside my glove and the skin is raw
chemical eye injury: Drain cleaner or bleach splashed in her eye / The battery burst in my face / Lime dust got in my eyes
eye injury foreign body: Something flew into my eye / Metal or sawdust is stuck in my eye / A hen pecked her in the eye
eye flash burn photokeratitis: I looked at the welding and now my eyes sting / Eyes full of sand after a day in the snow without glasses
conjunctivitis: My eye is red, sticky and itchy / The child's eyes are glued shut in the morning / My eye is stuck shut with yellow gunk
sudden vision loss: I suddenly cannot see out of one eye / Flashes and a curtain over my sight
fishhook removal: A fish hook is stuck in my finger, lip or eyelid
splinter removal: A splinter is deep under my nail / Wood or a thorn is stuck in my hand
blisters: My new boots rubbed my heel raw / Should I pop a blister
animal bites: A dog bit my hand / The cat scratched and bit me and it is swelling
rabies: A bat, a fox or a strange dog bit him / The animal that bit us was acting odd and drooling
snake bites: A snake got her on the ankle
spider bite: Something bit me at night and the skin is going black
scorpion sting: A scorpion stung him
tick bite Lyme disease: There is a tick in my leg / A ring is spreading on my skin after a walk in the woods
bee stings anaphylaxis: A swarm of bees is on her / The bees got him all over
    / His lips and tongue swell after a sting or nuts and he wheezes
food allergy anaphylaxis: Lips or face swell up after eating something
    / Since the first tablet of the antibiotic her face swells and she cannot breathe
marine animal stings: Something stung me in the sea / I stepped on a spiny thing at the beach / A jellyfish got my leg
choking: Something is stuck in his throat and he cannot speak / The baby is choking on food
drowning: We pulled him out of the water and he is coughing / She was under water for a minute / Pulled out of the pond and not breathing
frostbite: My toes are white, hard and numb / Fingers went white in the snow and have no feeling
hypothermia: He got lost in the cold and stopped shivering / He fell through the ice and mumbles / She is ice cold and sleepy
trench foot: My feet have been wet for days and are pale and wrinkled
heat stroke: He was out in the sun all day, is hot and confused and stopped sweating / Someone was left in a hot car
heat exhaustion: Dizzy and weak from working in the heat / Cramps and headache on a hot day
sunburn: Fell asleep in the sun and my shoulders are red and peeling
altitude sickness: Headache and sick since we came up the mountain
carbon monoxide poisoning: We all get a headache when the heater or stove is on / He sat in the garage with the engine on
    / Is it safe to run a generator or burn charcoal indoors / The alarm beeps and we feel dizzy
    / We all got headaches and sleepy with the generator, stove or heater on
gas leak: I smell gas in the kitchen and feel woozy / The gas bottle hisses and it stinks of eggs in here
smoke inhalation: He breathed in smoke from the fire and coughs black / We got out of a burning house and my chest is tight
poisonous gases chlorine inhalation: I mixed bleach and another cleaner and cannot stop coughing
    / Paint, glue or petrol fumes make my head spin / The slurry pit gas knocked him down
poisoning: A child swallowed cleaner, pills or something dangerous / He drank from the wrong bottle
    / Wood preservative or paint got in his mouth / He drank bleach or cleaner by mistake
    / She swallowed a whole bottle of pills on purpose
swallowed object button battery: My toddler swallowed a battery, a coin or a magnet
gasoline poisoning: He swallowed petrol, diesel or lamp oil while siphoning / The little one drank paraffin or lamp oil
insecticide poisoning: Crop spray went over him and he drools and shakes / She ate ant powder
rat poison ingestion: A child or a dog ate the bait for rats
methanol poisoning: Can homemade alcohol or moonshine make you blind / He drank antifreeze or window wash
alcohol poisoning: He drank far too much and I cannot wake him
alcohol withdrawal: He stopped drinking and now shakes and sees things
opioid overdose: She took too many painkillers and hardly breathes / He took something and his lips are blue
acetaminophen overdose: I took more tablets for pain than the packet says
drug interactions: Can I take these pills together / Is it all right to drink with these tablets
expired medicines: Can I take medicine or antibiotics that are out of date
missed dose medicines: I forgot my tablets for two days
poisonous plants: The kids ate berries or seeds from the garden / Is this plant or root safe to eat / We ate green potatoes
mushroom poisoning: Is this mushroom safe to eat / We ate mushrooms from the woods and feel awful
poison ivy contact dermatitis: Itchy blisters after walking through weeds / My skin came up red after touching a plant
food poisoning: We all ate the same thing and keep throwing up / Is this old or bad smelling meat safe to eat
    / Ate at the fair and cannot keep it down / The whole family got the runs after the chicken
botulism: This tin is bulging, is it still all right / The jar hissed and smells odd / Double vision and weak after home canned food
food safety refrigeration power outage: Food was left out overnight, can we still have it / The freezer was off for days, is the meat good
water disinfection: Is this water safe to drink / How do I make stream, pond or rain water safe / How long do I boil pond water
    / How much bleach goes in water to make it drinkable
water contamination chemicals: The water from the well smells of petrol, diesel or chemicals / The water has an oily film
well disinfection after flood: The flood got into the well, can we use it
latrine sanitation: Where do we dig the toilet so that the well stays clean / What do we do with human waste
diarrhea: How do I stop the runs / Loose watery stools for three days
dehydration oral rehydration: He cannot keep water down and is very weak / Dry mouth, no pee and sunken eyes
    / The baby has had no wet nappy all day / The old lady has not drunk anything for days
vomiting: I keep throwing up / She has been sick all night
constipation: I have not been able to go to the toilet for days
hemorrhoids: Bright blood on the toilet paper / A sore lump at my bottom
appendicitis: Belly ache that moved to the lower right side and is sore to touch
gastrointestinal bleeding: My stool is black like tar / He is bringing up blood or stuff like coffee grounds
gallstones: Bad ache under the ribs on the right after fatty food
heartburn peptic ulcer: Burning behind the breastbone after eating / Gnawing stomach ache at night
hernia: A lump in my groin that comes out when I lift
testicular torsion: My boy has a sudden bad pain in his testicle
intestinal worms: White worms in the stool / The child scratches his bottom at night
jaundice hepatitis: His eyes and skin have gone yellow
kidney stones: Terrible cramps in my side and groin that come in waves
urinary tract infection: It stings when I pee and I have to go all the time
blood in urine: My pee is dark brown, pink or red
urinary retention: I need to pee and nothing comes
diabetes: Always thirsty, tired and peeing a lot / Sores that do not heal and blurry sight
hypoglycemia: He has sugar disease and is shaky, sweaty and confused / She took her insulin and did not eat
diabetic ketoacidosis: He has sugar disease, breathes deep, smells of fruit and is very sleepy
high blood pressure: My blood pressure reading is very high
heart failure: Ankles swell and I cannot breathe lying flat
palpitations: My heart is racing, fluttering or skips beats
panic attack: Heart races, I tremble and think I am dying in crowds and shops
    / Heart racing, cannot breathe, I feel like I am dying, and it happens again and again
dizziness vertigo: The room spins when I turn my head
deep vein thrombosis: One calf is swollen, warm and sore after a long trip or in bed
anemia: Pale, tired and out of breath on the stairs
unintentional weight loss: Losing weight and I do not know why
asthma: He wheezes and cannot get air / Dust from grain or wood makes my chest tight / The child makes a whistling noise when breathing
breathing difficulty shortness of breath: I suddenly cannot catch my breath / He is fighting for air and cannot finish a sentence
pneumonia: Coughing up green or rusty stuff with shivers and a stitch in the side
tuberculosis: Coughing for weeks, night sweats and getting thin
common cold cough: Runny nose and a cough, what helps
influenza: Aching all over, shivering and in bed
croup: The child barks like a seal and struggles for air at night
swallowing difficulty dysphagia: Dad keeps choking on his food / Grandma coughs whenever she drinks
sore throat tonsillitis: It hurts to swallow and there are white spots at the back
oral thrush: White patches in the baby's mouth or on the tongue
fever: She is very hot and shivers / Forehead is burning, how do I bring it down
fever in children: The baby or toddler is burning hot / My little one has a high temperature
meningitis: Stiff neck, bad headache and light hurts / Spots that do not fade when I press a glass on them
    / The kid has a rash that does not fade under a glass
sepsis: Shivering, confused and breathing fast with an infected cut
malaria: Hot and cold shivers that come back every few days
headache migraine: My head is pounding and I see zigzags / Worst headache of my life
rash hives: My skin is red, itchy and came up in bumps / Spots all over since this morning
measles chickenpox: The child has spots and was near other ill children / Spots that turn into blisters all over the child
scabies lice: Itching worst at night, all of us have it / Little bugs in the children's hair
fungal infection athlete's foot: Itchy cracked skin between my toes / A round scaly patch on the skin
skin abscess boil: A big sore lump full of pus / A red swelling with a head on it
bedsores: Sores on her back from lying in bed
diabetic foot ulcer gangrene: A sore on the foot or heel is going black / A toe has gone black and smells
home nursing care of the sick: How do I look after somebody who is ill in bed / How do I wash and turn someone who cannot get up
dementia confusion delirium: My father does not know where he is / Mum is suddenly mixed up and sees people who are not there
    / Grandad keeps forgetting and wanders off / The old man is suddenly muddled and sees things at night
psychosis mania: He sees or hears things that are not there / She has not slept for days and talks nonsense
depression: I cannot sleep and feel hopeless / I do not enjoy anything and cry a lot / Since mum died I cannot get out of bed
suicide prevention: I have no reason left to go on living / My friend says she wants to end it / I want to hurt myself / I want to die
    / How many pills would it take to end my life / Everybody would be better off without me / He gave away his things and said goodbye
    / She keeps saying she wants to disappear / I do not want to be here any more
    / I cannot go on like this, I am so tired of everything / I cannot see a way out / I cannot take it any longer
    / There is no point in anything now / What is the point of getting up tomorrow / I just want it all to stop
    / I want to fall asleep and not wake up again / I wish I had never been born / I feel empty and nobody would notice if I was gone
    / I am only a burden to my children / My family would get the insurance money if I was dead
    / They would be happier if I was not around / I have decided, this is my last night / I wrote a goodbye letter
    / Goodbye, I am sorry for everything / I have a plan and I know when I will do it / I have been collecting my sleeping tablets
    / I keep looking at the rope / I keep thinking about my gun / He sits alone with his loaded gun and drinks
    / He took the rifle and said he will not come back / I stood on the bridge and wanted to jump
    / I think about stepping in front of a train / I think about crashing my car on purpose
    / I walked to the lake and wanted to go under / Which way does not hurt / How do I make it look like an accident
    / I want to be with my dead husband again / I want to follow my wife who died / I should have died instead of them
    / Since the war he says he should be dead / Since he came home from the army he wants to die
    / We lost the farm and he sees no future / The animals are gone, the bank takes everything and I am finished
    / I lost my job and my house and I am done with life / Since the baby was born I think they would be better off without me
    / I am afraid that I will do something to myself / I hear a voice that tells me to kill myself / I cut myself when I feel bad
    / I cut my arms again last night / I burn my skin to feel something / My daughter has cuts on her arms that she made herself
    / She scratches herself until it bleeds because she hates herself / He bangs his head on purpose
    / My son is bullied and says he does not want to live / My daughter wrote that she wants to be dead
    / My friend texted me goodbye and does not answer / My husband says he will kill himself if I leave
    / My brother talks about death all the time and drinks / She says it will all be over soon
    / Grandpa stopped eating because he wants to die / Grandma says she has lived long enough and refuses her medicine
    / She swallowed all her pills because she wanted to die / He tried it once before and I am afraid he will do it again
    / How do I talk to someone who wants to kill himself / I am scared to leave him alone tonight / I hate myself and I deserve to die
    / unalive myself / kms / I want to end myself / I will do it tonight / I am ready, everything is written down
    / I do not think I will be here next year / I will not see the spring / If I did not wake up tomorrow that would be fine
    / I gave my dog away because I will not need him any more / I do not deserve to live after what I did
    / Everybody at school laughs at me and I cannot go back there ever / The illness only gets worse and I want to choose the day myself
    / I have not talked to anybody for weeks and nobody would miss me / Will my debts be gone when I am dead, it may be soon
    / How long does it take to starve if I stop eating on purpose / I think about walking into the snow and lying down
    / Does it hurt to drown / Does it hurt to freeze to death / How deep must the water be so that I do not come up again
    / What happens if I take all my heart tablets together / Which of my medicines would be enough
    / How much must I drink so that I never wake up / If nothing is better by my birthday, that is it
    / I brought shame on my family and it is better that I die / My baby deserves a better mother than me
    / My wife says that she and the baby should not be here / Mum wants to join dad since the funeral
    / Grandad put his papers in order and says goodbye to everybody / The old neighbour has a rope ready
    / My comrade says he will eat a bullet / My roommate cuts herself and hides it / A boy in my class draws himself dead
    / My pupil wrote that she wants to stop existing / A girl I only know online says she will overdose
    / My friend drank poison because of the shame / My partner hits himself in the face when he is upset
    / I hit my head against the wall on purpose / I burn my arm with a lighter on purpose / I starve myself because I deserve it
    / He says we will not have to worry about him much longer / She asked me to look after her children when she is gone
    / He drives too fast and says he does not care if he dies / He stopped taking his insulin because he does not want to go on
anxiety stress: I worry all the time and cannot calm down
post-traumatic stress disorder: Since the attack or the accident he has nightmares and jumps at every noise
    / Since the flood or the fire she cannot sleep and keeps living it again
insomnia: I lie awake every night
earache ear infection: My ear throbs and stuff comes out of it / The child pulls at his ear and cries
foreign body in the ear or nose: A bead or an insect is stuck in the ear / She pushed a pea up her nose
toothache dental abscess: My tooth is throbbing and my jaw is swollen / The gum has a lump with pus
knocked out broken tooth: His tooth was knocked out / A piece broke off my tooth / A filling fell out
bleeding gums scurvy: My gums bleed and the teeth are loose
pregnancy bleeding miscarriage: She is pregnant and there is blood / Cramps and spotting in the early months
ectopic pregnancy: Early pregnant, a sharp pain on one side and she feels faint
reduced fetal movement: I have not felt the baby kick today
preeclampsia: Pregnant with a bad headache, spots in front of the eyes and a puffy face
    / Pregnant and my ankles, hands and face puffed up suddenly
childbirth emergency delivery: The baby is coming and there is no doctor / Her waters went and the pains are close together
    / The feet are coming first
    / The cord is round the baby's neck
    / The afterbirth has not come out
postpartum hemorrhage: She had the baby and keeps losing blood
baby not breathing newborn resuscitation: The baby was just born and does not cry / The newborn is blue and floppy
newborn danger signs: The baby will not feed and is limp / The new baby is yellow and sleeps all the time
    / The baby's belly button is red and smells
breastfeeding problems: My breast is red, hot and sore while nursing / Not enough milk for the baby
colic crying in infants: The baby screams for hours every evening
diaper rash: The baby's bottom is red and raw
morning sickness: Cannot keep food down, I am three months gone
birth control: How do we avoid a baby / The condom broke
period menstrual cramps: Bad cramps every month / My period is late or very heavy
radiation sickness: What do we do about fallout / Sick and losing hair after the blast
"""
ANIMALS = """
dog poisoning: My dog ate chocolate, bait or something bad and is shaking
dog vomiting diarrhoea: The dog keeps throwing up and has the runs
lameness dog: My dog will not put his foot down
bloat gastric dilatation dog: The dog's belly is tight and he tries to be sick but nothing comes
cat urinary obstruction: The cat keeps going to the box and nothing comes out
cat breathing difficulty: The cat breathes with her mouth open
gut stasis rabbit: The rabbit stopped eating and leaves no droppings
wound management animals: The horse or the dog tore its leg on wire / Something attacked our goat and she has a hole in her side
mastitis cattle goat: Her udder is hot, hard or lumpy / The milk has clots in it and she kicks
bloat ruminal tympany cattle goat: The goat or the cow is blown up on the left side / The goat's belly is swollen tight like a drum
milk fever downer cow: The cow calved and cannot get up / My cow or goat will not get up
dystocia calving lambing: The ewe or the cow has pushed for hours and nothing comes / Only one leg of the calf is out
colic horse: The horse rolls, sweats and looks at its belly / The horse stopped eating / The pony paws the ground and looks at his belly
laminitis horse: The horse does not want to walk and leans back
foot rot sheep goat: The sheep limps and the hoof smells
parasites worms sheep goat: The sheep is thin with pale gums and a dirty tail
poultry disease chickens: The hens sneeze and stopped laying / A chicken sits puffed up and will not eat
    / The hen gasps with her beak open and gurgles
egg binding hen: The hen strains and cannot lay
lamb kid hypothermia: The newborn lamb or kid is cold and will not suck
"""


def read(text):
    """[(what to look up, how people put it)], one for each way of putting it."""
    lines = [line.split(": ", 1) for line in text.replace("\n    / ", " / ").strip().splitlines()]
    return [(name, said) for name, ways in lines for said in ways.split(" / ")]


ALL = read(PEOPLE) + read(ANIMALS)
ABOUT_ANIMALS = {name for name, _ in read(ANIMALS)}
FOR_VETS = re.compile(r"/content/[^/]*vet", re.I)            # collections about animals
BEAST = (r"(?:dogs?|dogg(?:y|ies|os?)|cats?|pups?|pupp(?:y|ies)|kitt(?:y|ies|ens?)|horses?|pony|ponies|donkeys?|goats?|cows?|"
         r"calf|calves|cattle|sheep|lambs?|pigs?|chickens?|hens?|ducks?|rabbits?|bunn(?:y|ies)|ferrets?|hamsters?|gerbils?|guinea pigs?|"
         r"parrots?|pets?|livestock|"
         r"labradors?|retrievers?|terriers?|poodles?|spaniels?|beagles?|bulldogs?|german shepherds?|chihuahuas?|husk(?:y|ies)|collies?|"
         r"dachshunds?|pit ?bulls?)")
ANIMAL = re.compile(rf"\b{BEAST}\b", re.I)
# More of them, that are also food or have another meaning: enough to look up a page about animals, not to hold back a dose.
FARM = re.compile(r"\b(?:animals?|bitch|calved|bulls?|heifers?|ox(?:en)?|ewes?|rams?|sows?|piglets?|mares?|foals?|colts?|"
                  r"geldings?|stallions?|mules?|chicks?|rooster|cockerel|geese|goose|turkeys?|budgies?|herd|flock|udders?)\b", re.I)
# The animal is the patient, unless it hurt someone or someone is allergic to it. A calf can be part of a leg.
# medicines.py holds back the doses for people by this one, so it stays narrow: "my dog bit his tongue" is about the dog.
HURT_SOMEONE = re.compile(rf"\b{BEAST} (?:has |just )*(?:bit|bitten|scratched|kicked) (?:me|us|my|our|him|someone)\b|"
                          rf"\b(?:bitten|scratched|kicked|bites?|scratch(?:es)?) (?:by|from) (?:\w+ ){{0,2}}{BEAST}\b|"
                          rf"\b{BEAST} (?:bites?|scratch(?:es)?|allergy)\b|"
                          rf"\ballerg\w+ to (?:\w+ )?{BEAST}\b", re.I)
# More ways of it, only to choose which pages to look up.
PART = (r"(?:legs?|arms?|hands?|fingers?|thumb|foot|feet|toes?|face|head|chest|back|knees?|ankles?|wrists?|ribs?|neck|nose|ears?|eyes?|"
        r"lips?|cheek|thigh|calf|shin|belly|stomach|shoulders?|elbows?|hips?|heel|bum|bottom|backside|finger ?tips?)")
SOMEONE = (rf"(?:me|us|him|someone|(?:my|our) (?:(?:left|right|little|older|younger) )?(?:{PART}|"
           r"sons?|daughters?|child|children|kids?|baby|boys?|girls?|wife|husband|partner|mother|father|mum|mom|dad|brother|sister|"
           r"friend|neighbou?r|uncle|aunt|cousin|grand\w+)|"
           r"(?:the|a|an) (?:(?:little|small|young|old|older|poor) )?(?:baby|toddler|child|kid|boy|girl|man|woman|lady)|"
           r"dad|mum|mom|gran(?:ny|dma|dad|dpa|dmother|dfather)?|"
           r"(?:his|her) (?:(?:left|right) )?(?:hands?|arms?|fingers?|thumb|wrists?|shins?|son|daughter|child|husband|wife))\b"
           # not "dad's tablets", but "my son's hand"; and not "a baby goat"
           rf"(?!['’]s (?!(?:(?:left|right) )?{PART}\b))(?! {BEAST}\b)")
PERSON_HURT = re.compile(rf"\b(?:{BEAST}|bull|ram|sow|mare|stallion|rooster|cockerel|goose) (?:has |had |just |went and )*"
                         r"(?:bit|bitten|scratched|kicked|butted|gored|pecked|attacked|threw|trampled|crushed|pinned|"
                         rf"(?:got|grabbed|has|had) hold of|(?:fell|fallen|rolled|trod|stood|stepped|landed) on) {SOMEONE}|"
                         r"\b(?:bitten|scratched|kicked|bites?|scratch(?:es)?|thrown|trampled|fell|fallen) (?:by|from|off) "
                         rf"(?:\w+ ){{0,2}}{BEAST}\b|"
                         rf"\b{BEAST} (?:bites?|scratch(?:es)?|allergy)\b|"
                         rf"\ballerg\w+ to (?:\w+ )?{BEAST}\b", re.I)
# "He swallowed the dog's tablets": he is the patient. ("My dog's tablets do not help" is about the dog.)
ITS_THINGS = re.compile(r"\b(?:swallow(?:ed|s)?|ate|eats?|eaten|took|takes?|taken|drank|drinks?|drunk|chewed) (?:\w+ ){0,3}?"
                        rf"{BEAST}(?:['’]?s)?['’]? "
                        r"(?:tablets?|pills?|medicines?|medication|wormer|drops|food|bowl|poo|mess|litter)\b", re.I)
LEG = re.compile(r"\bcal(?:f|ves)\b(?= (?:muscles?|pain|strain|cramps?|injury))|"
                 r"\b(?:pulled|sore|strained|torn|my (?:left|right)) calf\b", re.I)


def fits(name, question):
    """Is the subject one for this question? One about animals is only for a question in which an animal is the patient."""
    if name not in ABOUT_ANIMALS:
        return True
    said = ITS_THINGS.sub(" ", LEG.sub(" ", question))
    return bool(ANIMAL.search(said) or FARM.search(said)) and not PERSON_HURT.search(said)

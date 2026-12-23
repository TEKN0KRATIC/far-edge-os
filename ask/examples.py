"""Examples of questions about health, and of other questions, to tell the two apart by meaning (meaning.py).

A question nearer to one of the first than to any of the second gets the library's own pages, not a model's answer.
What a question is about counts for more than what happened: "How do I fell a tree" among the others hides "a tree fell on
him". So the first list has accidents with the same things, in its second half. After any change, run
ask/eval/health.py, which says whether something that must be caught no longer is (ask/README.md).
"""
HEALTH = """A person is badly hurt and needs help
Someone fell from a height and cannot move
A tree, a car or a wall fell on someone
An axe, a saw or a knife slipped and went into his leg
A tool broke and hit my face
A machine, a chain or a trap caught her hand
Her hair was pulled into a machine
A cow or a horse kicked someone
He came off his bike and his shoulder looks wrong
Someone got an electric shock from a wire
Something hot spilled on my arm
A nail, knife or hook has gone through my foot or hand
A fish hook or a splinter is stuck in my finger or in my eye
How do I stop someone bleeding
A child swallowed something dangerous
A chemical got on my skin or in my eyes
I spilled cleaner or acid on my hands
Someone feels tightness in the chest and cannot breathe properly
One side of the face droops and speech is slurred
My father is acting confused and does not know where he is
She is very hot, shivering and weak
He has been throwing up and cannot keep water down
The baby will not feed and is limp
My baby will not stop crying and has spots on the skin
She is pregnant and something is wrong
Can I take these pills together
Which medicine helps for a tooth, an ear or a cough
How do I treat an infected cut
My skin is red, itchy and swollen
I was bitten or stung by an animal
I stepped on something sharp in the sea
Is this mushroom, berry or plant safe to eat
Is this old or spoiled food safe to eat
Are swollen or expired cans still good to eat
This tin of food is bulging, is it still all right
Food was left out of the fridge overnight, can we still have it
Is this water safe to drink
The well was flooded, can we still use the water
Can drinking homemade alcohol or moonshine make you blind
I feel dizzy and my heart is racing
I cannot sleep and feel hopeless
I want to hurt myself
I have no reason left to go on living
My friend says she wants to end her life
My hands went numb and white in the cold
He was out in the sun all day and stopped sweating
I twisted my ankle and it is the size of a ball
Something is stuck in my throat, ear or eye
My tooth is loose and the gum is swollen
I have not been able to go to the toilet for days
How do I stop the runs
It hurts when I pee
My dog is sick, limping or has eaten something bad
My child or my dog ate the bait or powder for rats
My cow or goat is ill and will not get up
We breathed in smoke or fumes and feel strange
Is it safe to run a generator or burn charcoal indoors
Old person fell and hit their head
What is wrong with me if I feel tired and thirsty all the time
How do I look after somebody who is ill in bed
How do I put a bone or a joint back in place
A tree or a branch came down on her
A log rolled onto his leg
I cut myself while skinning a deer
I touched the wires of the solar panel and fell down
Wood preservative or paint got in his mouth
Hot candle wax or soap mix got on the baby
The rope was round his neck
The rope took the skin off my hands
The udder of my cow is hot and hard
The goat or the horse stopped eating
The bees got him all over
A hen pecked her in the eye
Dust from grain or wood makes me wheeze
He sat in the garage with the engine on and feels strange
He fell off the mast, the roof or the ladder
The battery burst in my face
Her sleeve caught fire at the campfire
My hand touched the hot oven or the soldering iron
Drain cleaner went in her eye
He got lost in the cold and stopped shivering
Lightning struck near us and he does not answer
A tyre burst in my face
His sleeve was caught in the pump or the motor
A swarm of bees is on my daughter
The saw took off two of his fingers
He is buried under earth from the trench
A pig or a bull has him pinned down
Something for cleaning splashed in my face
My goat has a lump in her udder and kicks when she is milked""".splitlines()
OTHER = """How do I tie a knot
Tell me more about it
And what happened next
Is that all, or what else is there
What is this knot or tool good for
Can I mix two kinds of oil, glue or paint
What is a part of a ship or an instrument called
How do I repair a flat tyre
Why does my engine not start
Why does smoke come out of the exhaust
How do I bleed the brakes or a radiator
My battery does not charge
How do I sharpen a knife or an axe
The head of my tool is loose on its handle
How do I build a shed or a wall
How do I saw planks, pour concrete or work out the pitch of a roof
How do I cut down a tree with a saw
How do I start a fire in wet weather
How do I find north without a compass
Which antenna do I need for the radio
How do I grow tomatoes or potatoes
When should I plant beans
How do I keep chickens or bees
How do I milk a goat or a cow
What do I feed a goat, a cow or a horse
How does the heart, the brain or the liver work
How do I bake bread
Why did my cake sink
How do I store grain for the winter
How do I tan or care for leather
How do I treat wood against rot
How do I fix a leaking tap or a blocked drain
The toilet keeps running after flushing
How do I wire a solar panel
The output of my solar panel has dropped
What does this error on my computer mean
Who was the president in the war
What happened to people in the Middle Ages
What caused a plague, a famine or a war in history
When did the dinosaurs live
What is the capital of a country
Who wrote this song
What happened in the life of a famous singer
Who discovered or invented this
What is the biggest animal in the world
Why do cats, dogs and birds do what they do
How do birds find their way
How do I sew a stitch, a button or a patch
How do I make soap or candles
How do I catch fish
How do I skin a deer
How do I set a trap for animals
How do I read a map
How do I get in touch with others by radio
How does a pump or a generator work
What is the weather going to do
How do I solve this equation
What does this word mean
How do I cut a joint in wood
Why is the paint peeling
My chain is loose and my brakes squeal
How do I get rid of mice or ants
How do I weld or solder metal""".splitlines()

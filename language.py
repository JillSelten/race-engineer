"""The radio in other languages. The rest of the code speaks English; this turns it into the driver's language.

Whole sentences are matched and replaced, so a new English sentence needs a line here too.
"""
import re
import unicodedata

LANGUAGES = {"en": "English", "es": "Español", "fr": "Français", "it": "Italiano", "pt": "Português", "nl": "Nederlands"}
ENGLISH_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "it": "Italian", "pt": "Brazilian Portuguese", "nl": "Dutch"}
ORDER = ("es", "fr", "it", "pt", "nl")

# F1's own voice commands, from audio/2025/speech_recognition.xml in the game folder.
GAME_PHRASES = {
    "en": {"soft": "set soft tyres", "medium": "set medium tyres", "hard": "set hard tyres",
           "inter": "set intermediates", "wet": "set full wets"},
    "es": {"soft": "ruedas suaves", "medium": "ruedas medio", "hard": "ruedas duras",
           "inter": "montar gomas intermedias", "wet": "montar gomas de lluvia"},
    "fr": {"soft": "gommes tendres", "medium": "gommes medium", "hard": "gommes dures",
           "inter": "gommes intermédiaires", "wet": "gommes pluie"},
    "it": {"soft": "monta gomme morbide", "medium": "monta gomme medie", "hard": "monta gomme dure",
           "inter": "monta gomme intermedi", "wet": "monta gomme da bagnato"},
    "pt": {"soft": "definir pneus leves", "medium": "definir pneus médios", "hard": "definir pneus duros",
           "inter": "colocar pneus intermediários", "wet": "colocar pneus de chuva"},
}
GAME_PHRASES["nl"] = GAME_PHRASES["en"]                 # the game doesn't speak Dutch

# English | Spanish | French | Italian | Portuguese | Dutch. {0}, {1} and {2} are filled in, and translated if they are in WORDS.
# The first line that fits is used, so a longer one goes before a shorter one it could be mistaken for.
# [one/more] depends on {0}: the first part is for exactly 1. In the English either part fits.
SENTENCES = """
Radio check.|Prueba de radio.|Test radio.|Prova radio.|Teste de rádio.|Radiocheck.
I'm with you.|Estoy contigo.|Je suis avec toi.|Sono con te.|Estou com você.|Ik ben bij je.
Nice, {0}, that's your best so far.|Bien, {0}, tu mejor vuelta hasta ahora.|Bien, {0}, ton meilleur tour jusqu'ici.|Bene, {0}, il tuo miglior giro finora.|Boa, {0}, sua melhor volta até agora.|Mooi, {0}, je beste tot nu toe.
That was a {0}.|Vuelta en {0}.|Tour en {0}.|Giro in {0}.|Volta em {0}.|Dat was een {0}.
You're past number {0}.|Has pasado al número {0}.|Tu as passé le numéro {0}.|Hai passato il numero {0}.|Você passou o número {0}.|Je bent nummer {0} voorbij.
You're past {0}.|Has pasado a {0}.|Tu as passé {0}.|Hai passato {0}.|Você passou {0}.|Je bent {0} voorbij.
{0} got past you.|{0} te ha pasado.|{0} t'a passé.|{0} ti ha passato.|{0} passou você.|{0} is je voorbij.
You're P{0}.|Vas P{0}.|Tu es P{0}.|Sei P{0}.|Você está em P{0}.|Je staat P{0}.
{0} to the car ahead, {1} to the one behind.|{0} con el de delante, {1} con el de detrás.|{0} sur la voiture devant, {1} sur celle de derrière.|{0} da quello davanti, {1} su quello dietro.|{0} para o carro da frente, {1} para o de trás.|{0} op de auto voor je, {1} op die achter je.
{0} is {1} seconds ahead.|{0} va {1} segundos por delante.|{0} est {1} secondes devant.|{0} è {1} secondi davanti.|{0} está {1} segundos à frente.|{0} zit {1} seconden voor je.
{0} is {1} seconds behind.|{0} va {1} segundos por detrás.|{0} est {1} secondes derrière.|{0} è {1} secondi dietro.|{0} está {1} segundos atrás.|{0} zit {1} seconden achter je.
You're catching the car ahead, {0} a lap.|Estás alcanzando al de delante, {0} por vuelta.|Tu rattrapes la voiture devant, {0} par tour.|Stai prendendo quello davanti, {0} al giro.|Você está alcançando o carro da frente, {0} por volta.|Je haalt de auto voor je in, {0} per ronde.
You're catching them, {0} a lap.|Lo estás alcanzando, {0} por vuelta.|Tu le rattrapes, {0} par tour.|Lo stai prendendo, {0} al giro.|Você está alcançando, {0} por volta.|Je loopt op hem in, {0} per ronde.
You're catching {0}, {1} a lap.|Estás alcanzando a {0}, {1} por vuelta.|Tu rattrapes {0}, {1} par tour.|Stai prendendo {0}, {1} al giro.|Você está alcançando {0}, {1} por volta.|Je loopt in op {0}, {1} per ronde.
You'll be there in about {0} [lap/laps].|Lo tendrás en unas {0} [vuelta/vueltas].|Tu y seras dans environ {0} [tour/tours].|Ci sarai tra circa {0} [giro/giri].|Você chega nele em cerca de {0} [volta/voltas].|Je bent er over ongeveer {0} [ronde/ronden].
The car behind is catching you, {0} a lap.|El de detrás te está alcanzando, {0} por vuelta.|La voiture derrière te rattrape, {0} par tour.|Quello dietro ti sta prendendo, {0} al giro.|O carro de trás está te alcançando, {0} por volta.|De auto achter je loopt in, {0} per ronde.
They're catching you, {0} a lap.|Te está alcanzando, {0} por vuelta.|Il te rattrape, {0} par tour.|Ti sta prendendo, {0} al giro.|Está te alcançando, {0} por volta.|Die loopt in, {0} per ronde.
{0} is catching you, {1} a lap.|{0} te está alcanzando, {1} por vuelta.|{0} te rattrape, {1} par tour.|{0} ti sta prendendo, {1} al giro.|{0} está te alcançando, {1} por volta.|{0} loopt op je in, {1} per ronde.
They'll be here in about {0} [lap/laps].|Lo tendrás detrás en unas {0} [vuelta/vueltas].|Il sera là dans environ {0} [tour/tours].|Sarà qui tra circa {0} [giro/giri].|Chega em cerca de {0} [volta/voltas].|Die is er over ongeveer {0} [ronde/ronden].
They're pulling away, {0} a lap.|Se está escapando, {0} por vuelta.|Il s'éloigne, {0} par tour.|Si sta allontanando, {0} al giro.|Está se afastando, {0} por volta.|Die loopt weg, {0} per ronde.
Their tyres are {0} laps older than yours.|Sus neumáticos tienen {0} vueltas más que los tuyos.|Ses pneus ont {0} tours de plus que les tiens.|Le sue gomme hanno {0} giri più delle tue.|Os pneus dele têm {0} voltas a mais que os seus.|Zijn banden zijn {0} ronden ouder dan die van jou.
Their tyres are {0} laps fresher than yours.|Sus neumáticos tienen {0} vueltas menos que los tuyos.|Ses pneus ont {0} tours de moins que les tiens.|Le sue gomme hanno {0} giri meno delle tue.|Os pneus dele têm {0} voltas a menos que os seus.|Zijn banden zijn {0} ronden verser dan die van jou.
Attack into the next corner.|Ataca en la próxima curva.|Attaque au prochain virage.|Attacca alla prossima curva.|Ataque na próxima curva.|Val aan in de volgende bocht.
Defend into the next corner, cover the inside.|Defiende en la próxima curva, cubre el interior.|Défends au prochain virage, couvre l'intérieur.|Difendi alla prossima curva, copri l'interno.|Defenda na próxima curva, cubra a parte de dentro.|Verdedig in de volgende bocht, dek de binnenkant af.
Your battery is low.|Tienes poca batería.|Ta batterie est faible.|La batteria è scarica.|Sua bateria está baixa.|Je accu is bijna leeg.
Charge it first, then attack.|Cárgala primero y luego ataca.|Recharge-la d'abord, puis attaque.|Prima ricaricala, poi attacca.|Carregue primeiro, depois ataque.|Laad eerst op, val dan aan.
{0} behind you is boxing.|{0}, detrás de ti, entra a boxes.|{0}, derrière toi, rentre aux stands.|{0}, dietro di te, rientra ai box.|{0}, atrás de você, vai para o box.|{0} achter je gaat naar binnen.
{0} is boxing.|{0} entra a boxes.|{0} rentre aux stands.|{0} rientra ai box.|{0} vai para o box.|{0} gaat naar binnen.
Push now.|Aprieta ahora.|Attaque maintenant.|Spingi adesso.|Acelere agora.|Nu alles geven.
Push now to stay ahead.|Aprieta ahora para seguir delante.|Attaque maintenant pour rester devant.|Spingi adesso per restare davanti.|Acelere agora para ficar na frente.|Nu alles geven om voor te blijven.
Attack.|Ataca.|Attaque.|Attacca.|Ataque.|Val aan.
Defend.|Defiende.|Défends.|Difendi.|Defenda.|Verdedig.
Not yet.|Todavía no.|Pas encore.|Non ancora.|Ainda não.|Nog niet.
Save that for the race.|Guárdalo para la carrera.|Garde ça pour la course.|Tienilo per la gara.|Guarde isso para a corrida.|Bewaar dat voor de race.
There's nobody close enough to fight.|No hay nadie cerca con quien luchar.|Il n'y a personne d'assez proche.|Non c'è nessuno abbastanza vicino.|Não há ninguém perto o bastante.|Er is niemand dichtbij genoeg.
Your best chance to pass is into corner {0}.|Tu mejor ocasión para adelantar es la curva {0}.|Ta meilleure chance de dépasser est au virage {0}.|La migliore occasione per passare è la curva {0}.|Sua melhor chance de passar é na curva {0}.|Je beste kans om in te halen is bocht {0}.
{0} is right behind you.|{0} está justo detrás de ti.|{0} est juste derrière toi.|{0} è proprio dietro di te.|{0} está logo atrás de você.|{0} zit vlak achter je.
Nobody ahead.|Nadie delante.|Personne devant.|Nessuno davanti.|Ninguém na frente.|Niemand voor je.
Nobody behind.|Nadie detrás.|Personne derrière.|Nessuno dietro.|Ninguém atrás.|Niemand achter je.
{0} to the car behind.|{0} con el de detrás.|{0} sur celle de derrière.|{0} su quello dietro.|{0} para o de trás.|{0} op de auto achter je.
{0} to the car ahead.|{0} con el de delante.|{0} sur la voiture devant.|{0} da quello davanti.|{0} para o carro da frente.|{0} op de auto voor je.
{0} to the one behind.|{0} con el de detrás.|{0} sur celle de derrière.|{0} su quello dietro.|{0} para o de trás.|{0} op die achter je.
Last lap.|Última vuelta.|Dernier tour.|Ultimo giro.|Última volta.|Laatste ronde.
Bring it home.|Tráelo a casa.|Ramène-la à la maison.|Portala a casa.|Traz para casa.|Breng hem thuis.
{0} laps to go.|Quedan {0} vueltas.|Encore {0} tours.|Mancano {0} giri.|Faltam {0} voltas.|Nog {0} ronden.
Fuel is short by {0} lap[/s].|Falta combustible para [una vuelta/{0} vueltas].|Il manque [un tour/{0} tours] de carburant.|Manca carburante per [un giro/{0} giri].|Falta combustível para [uma volta/{0} voltas].|Je komt [een ronde/{0} ronden] brandstof tekort.
Lift and coast.|Levanta antes de frenar.|Lève le pied avant de freiner.|Alza il piede prima di frenare.|Tire o pé antes de frear.|Gas los voor je remt.
Fuel is good, {0} laps in hand.|Bien de combustible, sobran {0} vueltas.|Carburant bon, {0} tours d'avance.|Carburante a posto, {0} giri di margine.|Combustível bom, sobram {0} voltas.|Brandstof is goed, {0} ronden over.
You can push.|Puedes apretar.|Tu peux attaquer.|Puoi spingere.|Pode acelerar.|Je mag pushen.
Tyres have less than a lap left.|A los neumáticos les queda menos de una vuelta.|Il reste moins d'un tour dans les pneus.|Le gomme hanno ancora meno di un giro.|Os pneus têm menos de uma volta.|De banden houden het nog geen ronde vol.
Tyres have about {0} lap[/s] left in them.|A los neumáticos les [queda más o menos una vuelta/quedan unas {0} vueltas].|Il reste environ [un tour/{0} tours] dans les pneus.|Le gomme hanno ancora circa [un giro/{0} giri].|Os pneus têm mais [ou menos uma volta/umas {0} voltas].|De banden gaan nog ongeveer [een ronde/{0} ronden] mee.
Tyres have about {0} lap[/s] left.|A los neumáticos les [queda más o menos una vuelta/quedan unas {0} vueltas].|Il reste environ [un tour/{0} tours] dans les pneus.|Le gomme hanno ancora circa [un giro/{0} giri].|Os pneus têm mais [ou menos uma volta/umas {0} voltas].|De banden gaan nog ongeveer [een ronde/{0} ronden] mee.
Plan to box soon.|Prepárate para parar pronto.|Prépare-toi à rentrer bientôt.|Preparati a rientrare presto.|Prepare-se para parar em breve.|Bereid je voor op een stop.
Box before then.|Entra en boxes antes.|Rentre avant.|Rientra prima.|Pare antes disso.|Kom voor die tijd binnen.
Fuel for less than two laps.|Combustible para menos de dos vueltas.|Moins de deux tours de carburant.|Carburante per meno di due giri.|Combustível para menos de duas voltas.|Brandstof voor minder dan twee ronden.
Come in soon.|Entra pronto.|Rentre bientôt.|Rientra presto.|Volte logo.|Kom snel binnen.
Chequered flag.|Bandera a cuadros.|Drapeau à damier.|Bandiera a scacchi.|Bandeira quadriculada.|Finishvlag.
Good job.|Buen trabajo.|Bon travail.|Ottimo lavoro.|Bom trabalho.|Goed gedaan.
Safety car, safety car.|Safety car, safety car.|Safety car, safety car.|Safety car, safety car.|Safety car, safety car.|Safety car, safety car.
Virtual safety car, virtual safety car.|Safety car virtual, safety car virtual.|Safety car virtuelle, safety car virtuelle.|Virtual safety car, virtual safety car.|Safety car virtual, safety car virtual.|Virtual safety car, virtual safety car.
Mind your delta.|Respeta el delta.|Respecte ton delta.|Rispetta il delta.|Respeite o delta.|Let op je delta.
This could be a cheap stop.|Podría ser una parada barata.|Ça peut être un arrêt pas cher.|Può essere una sosta economica.|Pode ser uma parada barata.|Dit kan een goedkope stop zijn.
Consider boxing.|Piensa en parar.|Pense à rentrer.|Pensa a rientrare.|Pense em parar.|Denk aan een stop.
Safety car ending.|Se retira el safety car.|La safety car va rentrer.|La safety car sta per rientrare.|O safety car vai sair.|De safety car gaat naar binnen.
Virtual safety car ending.|Termina el safety car virtual.|Fin de la safety car virtuelle.|Fine della virtual safety car.|Fim do safety car virtual.|Einde virtual safety car.
Get ready to go.|Prepárate para salir.|Prépare-toi à repartir.|Preparati a ripartire.|Prepare-se para acelerar.|Maak je klaar.
Yellow flag, be careful.|Bandera amarilla, cuidado.|Drapeau jaune, attention.|Bandiera gialla, attenzione.|Bandeira amarela, cuidado.|Gele vlag, voorzichtig.
Green flag.|Bandera verde.|Drapeau vert.|Bandiera verde.|Bandeira verde.|Groene vlag.
Green flag, green flag.|Bandera verde, bandera verde.|Drapeau vert, drapeau vert.|Bandiera verde, bandiera verde.|Bandeira verde, bandeira verde.|Groene vlag, groene vlag.
The race is on.|Seguimos en carrera.|La course reprend.|La gara riparte.|A corrida recomeça.|We racen weer.
Blue flag, let them by.|Bandera azul, déjale pasar.|Drapeau bleu, laisse passer.|Bandiera blu, lascia passare.|Bandeira azul, deixe passar.|Blauwe vlag, laat ze erlangs.
Black flag.|Bandera negra.|Drapeau noir.|Bandiera nera.|Bandeira preta.|Zwarte vlag.
We're out of this one.|Estamos fuera de esta.|C'est fini pour nous.|Per noi è finita.|Estamos fora desta.|Dit was het voor ons.
We have a penalty.|Tenemos una sanción.|On a une pénalité.|Abbiamo una penalità.|Temos uma punição.|We hebben een straf.
Penalty.|Sanción.|Pénalité.|Penalità.|Punição.|Straf.
{0} second[/s] in total.|[Un segundo/{0} segundos] en total.|[Une seconde/{0} secondes] au total.|[Un secondo/{0} secondi] in totale.|[Um segundo/{0} segundos] no total.|[Een seconde/{0} seconden] in totaal.
Track limits.|Límites de pista.|Limites de piste.|Limiti della pista.|Limites de pista.|Baanlimieten.
That's {0} warning[/s].|Llevas [un aviso/{0} avisos].|Ça fait [un avertissement/{0} avertissements].|[Primo avvertimento/Avvertimenti: {0}].|[É o primeiro aviso/Já são {0} avisos].|Dat is [je eerste waarschuwing/waarschuwing {0}].
The plan is to box on lap {0}, lap {1} at the latest.|El plan es entrar en la vuelta {0}, como tarde en la {1}.|Le plan, c'est de rentrer au tour {0}, au plus tard au tour {1}.|Il piano è rientrare al giro {0}, al più tardi al giro {1}.|O plano é parar na volta {0}, no máximo na volta {1}.|Het plan is een stop in ronde {0}, uiterlijk ronde {1}.
The plan is to box on lap {0}.|El plan es entrar en la vuelta {0}.|Le plan, c'est de rentrer au tour {0}.|Il piano è rientrare al giro {0}.|O plano é parar na volta {0}.|Het plan is een stop in ronde {0}.
Pit window opens next lap.|La ventana de parada se abre en la próxima vuelta.|La fenêtre d'arrêt s'ouvre au prochain tour.|La finestra per la sosta si apre al prossimo giro.|A janela de parada abre na próxima volta.|Het pitvenster gaat volgende ronde open.
The pit window is open.|La ventana de parada está abierta.|La fenêtre d'arrêt est ouverte.|La finestra per la sosta è aperta.|A janela de parada está aberta.|Het pitvenster is open.
Last lap of the pit window.|Última vuelta de la ventana de parada.|Dernier tour de la fenêtre d'arrêt.|Ultimo giro della finestra per la sosta.|Última volta da janela de parada.|Laatste ronde van het pitvenster.
You'd come out around P{0}.|Saldrías más o menos P{0}.|Tu ressortirais vers P{0}.|Usciresti più o meno in P{0}.|Você voltaria mais ou menos em P{0}.|Je komt dan ongeveer op P{0} terug.
Box, box.|Box, box.|Box, box.|Box, box.|Box, box.|Box, box.
You're out in P{0}.|Sales P{0}.|Tu ressors P{0}.|Sei uscito in P{0}.|Você saiu em P{0}.|Je komt terug op P{0}.
The stop took {0} seconds.|La parada duró {0} segundos.|L'arrêt a duré {0} secondes.|La sosta è durata {0} secondi.|A parada levou {0} segundos.|De stop duurde {0} seconden.
You have a drive-through penalty.|Tienes que cumplir un drive-through.|Tu as un drive-through à faire.|Hai un drive-through da scontare.|Você tem um drive-through para cumprir.|Je hebt een drive-through.
You have a stop-go penalty.|Tienes que cumplir un stop and go.|Tu as un stop and go à faire.|Hai uno stop and go da scontare.|Você tem um stop and go para cumprir.|Je hebt een stop-and-go.
You still have a penalty to serve.|Aún tienes una sanción por cumplir.|Tu as encore une pénalité à purger.|Hai ancora una penalità da scontare.|Você ainda tem uma punição para cumprir.|Je moet nog een straf inlossen.
Come through the pits to serve it.|Pasa por boxes para cumplirla.|Passe par les stands pour la purger.|Passa dai box per scontarla.|Passe pelos boxes para cumprir.|Rij door de pits om hem in te lossen.
Tyres are finished.|Los neumáticos están acabados.|Les pneus sont finis.|Le gomme sono finite.|Os pneus acabaram.|De banden zijn op.
Box this lap, box, box.|Entra esta vuelta, box, box.|Rentre ce tour, box, box.|Rientra in questo giro, box, box.|Pare nesta volta, box, box.|Box deze ronde, box, box.
Tyres are getting worn, {0} is the worst at {1} percent.|Los neumáticos se gastan, el peor es {0} con un {1} por ciento.|Les pneus s'usent, le pire est {0} à {1} pour cent.|Le gomme si consumano, la peggiore è {0} al {1} per cento.|Os pneus estão gastando, o pior é {0} com {1} por cento.|De banden slijten, {0} is het slechtst met {1} procent.
Fronts are overheating.|Los delanteros se sobrecalientan.|Les pneus avant surchauffent.|Le anteriori si surriscaldano.|Os dianteiros estão superaquecendo.|De voorbanden worden te heet.
Rears are overheating.|Los traseros se sobrecalientan.|Les pneus arrière surchauffent.|Le posteriori si surriscaldano.|Os traseiros estão superaquecendo.|De achterbanden worden te heet.
Ease off a little.|Afloja un poco.|Lève un peu le pied.|Alza un po' il ritmo.|Alivie um pouco.|Doe even rustig aan.
Rain expected in about {0} minute[/s].|Lluvia en [más o menos un minuto/unos {0} minutos].|Pluie dans environ [une minute/{0} minutes].|Pioggia tra circa [un minuto/{0} minuti].|Chuva em cerca de [um minuto/{0} minutos].|Regen over ongeveer [een minuut/{0} minuten].
Rain expected very soon.|Lluvia muy pronto.|Pluie très bientôt.|Pioggia a momenti.|Chuva muito em breve.|Het gaat zo regenen.
It's raining.|Está lloviendo.|Il pleut.|Piove.|Está chovendo.|Het regent.
Think about intermediates.|Piensa en los intermedios.|Pense aux intermédiaires.|Pensa alle intermedie.|Pense nos intermediários.|Denk aan intermediates.
Good job, that's P{0}.|Buen trabajo, ya eres P{0}.|Bien joué, tu es P{0}.|Ottimo, sei P{0}.|Bom trabalho, agora é P{0}.|Goed gedaan, dat is P{0}.
We've dropped to P{0}.|Hemos caído a P{0}.|On est descendu à P{0}.|Siamo scesi in P{0}.|Caímos para P{0}.|We zijn teruggevallen naar P{0}.
Head down.|Concéntrate.|Reste concentré.|Testa bassa.|Foco.|Kop erbij.
Car left.|Coche a la izquierda.|Voiture à gauche.|Auto a sinistra.|Carro à esquerda.|Auto links.
Car right.|Coche a la derecha.|Voiture à droite.|Auto a destra.|Carro à direita.|Auto rechts.
Three wide, you're in the middle.|Tres en paralelo, vas en medio.|Trois voitures côte à côte, tu es au milieu.|Tre affiancati, sei in mezzo.|Três lado a lado, você está no meio.|Drie naast elkaar, jij zit in het midden.
Clear.|Libre.|C'est libre.|Libero.|Livre.|Vrij.
Clear left.|Izquierda libre.|Libre à gauche.|Libero a sinistra.|Esquerda livre.|Links vrij.
Clear right.|Derecha libre.|Libre à droite.|Libero a destra.|Direita livre.|Rechts vrij.
Fast car behind.|Coche rápido detrás.|Voiture rapide derrière.|Auto veloce dietro.|Carro rápido atrás.|Snelle auto achter je.
Fast car behind, on your left.|Coche rápido detrás, por la izquierda.|Voiture rapide derrière, à gauche.|Auto veloce dietro, a sinistra.|Carro rápido atrás, pela esquerda.|Snelle auto achter je, links.
Fast car behind, on your right.|Coche rápido detrás, por la derecha.|Voiture rapide derrière, à droite.|Auto veloce dietro, a destra.|Carro rápido atrás, pela direita.|Snelle auto achter je, rechts.
Car behind is within a second.|El de detrás está a menos de un segundo.|La voiture derrière est à moins d'une seconde.|Quello dietro è a meno di un secondo.|O carro de trás está a menos de um segundo.|De auto achter je zit binnen een seconde.
Overtake available.|Puedes adelantar.|Dépassement disponible.|Sorpasso disponibile.|Ultrapassagem disponível.|Je kunt inhalen.
I've got a setup idea for you.|Tengo una idea para los reglajes.|J'ai une idée de réglage pour toi.|Ho un'idea per l'assetto.|Tenho uma ideia de acerto para você.|Ik heb een idee voor je afstelling.
Have a look when you're back in the garage.|Mírala cuando vuelvas al garaje.|Regarde-la quand tu seras au garage.|Guardala quando torni ai box.|Dê uma olhada quando voltar à garagem.|Kijk er even naar als je terug bent in de garage.
Your race review is ready.|El análisis de tu carrera está listo.|L'analyse de ta course est prête.|L'analisi della tua gara è pronta.|A análise da sua corrida está pronta.|De analyse van je race staat klaar.
Box this lap for softs, you're doing a great job.|Entra esta vuelta por blandos, lo estás haciendo genial.|Rentre ce tour pour des tendres, tu fais du super boulot.|Rientra in questo giro per le morbide, stai andando alla grande.|Pare nesta volta para os macios, você está indo muito bem.|Box deze ronde voor softs, je doet het geweldig.
Next corner, {0}.|Próxima curva, {0}.|Prochain virage, {0}.|Prossima curva, {0}.|Próxima curva, {0}.|Volgende bocht, {0}.
Corner after this one, {0}.|La curva después de esta, {0}.|Le virage d'après, {0}.|La curva dopo questa, {0}.|A curva depois desta, {0}.|De bocht hierna, {0}.
Corner {0}, {1}.|Curva {0}, {1}.|Virage {0}, {1}.|Curva {0}, {1}.|Curva {0}, {1}.|Bocht {0}, {1}.
That's better.|Eso está mejor.|C'est mieux.|Così va meglio.|Assim está melhor.|Dat is beter.
You found {0} seconds where I coached you.|Has ganado {0} segundos donde te aconsejé.|Tu as gagné {0} seconde là où je t'ai conseillé.|Hai guadagnato {0} secondi dove ti ho consigliato.|Você ganhou {0} segundos onde eu orientei.|Je hebt {0} seconden gewonnen waar ik je hielp.
Sorry, I lost that one.|Perdona, no te he entendido.|Désolé, je n'ai pas compris.|Scusa, non ho capito.|Desculpe, não entendi.|Sorry, dat verstond ik niet.
Ask me again.|Pregúntame otra vez.|Redemande-moi.|Chiedimelo di nuovo.|Pergunte de novo.|Vraag het nog eens.
I need a couple of clean laps before I can compare corners.|Necesito un par de vueltas limpias para comparar curvas.|Il me faut quelques tours propres pour comparer les virages.|Mi servono un paio di giri puliti per confrontare le curve.|Preciso de algumas voltas limpas para comparar as curvas.|Ik heb een paar schone ronden nodig om bochten te vergelijken.
You're very consistent.|Eres muy constante.|Tu es très régulier.|Sei molto costante.|Você está muito constante.|Je rijdt heel constant.
No corner stands out.|Ninguna curva destaca.|Aucun virage ne ressort.|Nessuna curva spicca.|Nenhuma curva se destaca.|Er springt geen bocht uit.
You lose the most in corner {0}, {1} seconds a lap.|Donde más pierdes es en la curva {0}, {1} segundos por vuelta.|C'est au virage {0} que tu perds le plus, {1} seconde par tour.|Perdi di più alla curva {0}, {1} secondi al giro.|Você perde mais na curva {0}, {1} segundos por volta.|Je verliest het meest in bocht {0}, {1} seconden per ronde.
You lose a little in corner {0}.|Pierdes un poco en la curva {0}.|Tu perds un peu au virage {0}.|Perdi qualcosa alla curva {0}.|Você perde um pouco na curva {0}.|Je verliest een beetje in bocht {0}.
Compared with your best lap: {0}.|Comparado con tu mejor vuelta: {0}.|Par rapport à ton meilleur tour : {0}.|Rispetto al tuo miglior giro: {0}.|Comparado com sua melhor volta: {0}.|Vergeleken met je beste ronde: {0}.
I have no telemetry yet.|Todavía no tengo telemetría.|Je n'ai pas encore de télémétrie.|Non ho ancora la telemetria.|Ainda não tenho telemetria.|Ik heb nog geen telemetrie.
Get out on track and I'll pick you up.|Sal a pista y te sigo.|Va en piste et je te suis.|Vai in pista e ti seguo.|Vá para a pista e eu acompanho você.|Ga de baan op, dan volg ik je.
I can't change tyres in {0}.|No puedo cambiar neumáticos en {0}.|Je ne peux pas changer les pneus dans {0}.|Non posso cambiare le gomme in {0}.|Não posso trocar pneus no {0}.|Ik kan geen banden wisselen in {0}.
Pick them in the pit menu when you stop.|Elígelos en el menú de boxes al parar.|Choisis-les dans le menu des stands à l'arrêt.|Sceglile nel menu dei box quando ti fermi.|Escolha no menu dos boxes quando parar.|Kies ze in het pitmenu als je stopt.
Copy.|Recibido.|Reçu.|Ricevuto.|Copiado.|Begrepen.
Loud and clear.|Alto y claro.|Cinq sur cinq.|Forte e chiaro.|Alto e claro.|Luid en duidelijk.
I didn't see your start.|No vi tu salida.|Je n'ai pas vu ton départ.|Non ho visto la tua partenza.|Não vi sua largada.|Ik heb je start niet gezien.
That one's for the game, so check the pit menu shows it.|Eso es para el juego, mira que salga en el menú de boxes.|Ça, c'est pour le jeu, vérifie le menu des stands.|Quello è per il gioco, controlla il menu dei box.|Esse é para o jogo, confira no menu dos boxes.|Dat is voor het spel, dus kijk of het in het pitmenu staat.
I can't set that myself.|Yo no puedo cambiarlo.|Je ne peux pas le faire moi-même.|Non posso farlo io.|Eu não consigo mudar isso.|Dat kan ik zelf niet instellen.
Tell the game: {0}.|Dile al juego: {0}.|Dis au jeu : {0}.|Di' al gioco: {0}.|Diga ao jogo: {0}.|Zeg tegen het spel: {0}.
I can only work on setups in F1 24 and F1 25.|Solo puedo trabajar los reglajes en F1 24 y F1 25.|Je ne peux travailler les réglages que dans F1 24 et F1 25.|Posso lavorare sull'assetto solo in F1 24 e F1 25.|Só posso trabalhar no acerto no F1 24 e no F1 25.|Ik kan alleen helpen met de afstelling in F1 24 en F1 25.
{0} {1} in the tank.|{0} {1} en el depósito.|{0} {1} dans le réservoir.|{0} {1} nel serbatoio.|{0} {1} no tanque.|{0} {1} in de tank.
I need a full lap to work out the range.|Necesito una vuelta completa para calcular.|Il me faut un tour complet pour calculer.|Mi serve un giro completo per calcolare.|Preciso de uma volta completa para calcular.|Ik heb een volle ronde nodig om dat uit te rekenen.
Fuel for {0} lap[/s].|Combustible para [una vuelta/{0} vueltas].|Du carburant pour [un tour/{0} tours].|Carburante per [un giro/{0} giri].|Combustível para [uma volta/{0} voltas].|Brandstof voor [een ronde/{0} ronden].
Fuel for {0} lap[/s], just enough.|Combustible para [una vuelta/{0} vueltas], lo justo.|Du carburant pour [un tour/{0} tours], juste ce qu'il faut.|Carburante per [un giro/{0} giri], giusto quanto serve.|Combustível para [uma volta/{0} voltas], na conta certa.|Brandstof voor [een ronde/{0} ronden], precies genoeg.
Fuel for {0} lap[/s], {1} more than we need.|Combustible para [una vuelta/{0} vueltas], {1} más de lo necesario.|Du carburant pour [un tour/{0} tours], {1} de plus que nécessaire.|Carburante per [un giro/{0} giri], {1} più del necessario.|Combustível para [uma volta/{0} voltas], {1} a mais que o necessário.|Brandstof voor [een ronde/{0} ronden], {1} meer dan nodig.
Fuel for {0} lap[/s], {1} short.|Combustible para [una vuelta/{0} vueltas], faltan {1}.|Du carburant pour [un tour/{0} tours], il en manque {1}.|Carburante per [un giro/{0} giri], ne mancano {1}.|Combustível para [uma volta/{0} voltas], faltam {1}.|Brandstof voor [een ronde/{0} ronden], {1} te weinig.
Worst tyre is {0} percent worn.|El peor neumático está gastado al {0} por ciento.|Le pire pneu est usé à {0} pour cent.|La gomma peggiore è consumata al {0} per cento.|O pior pneu está {0} por cento gasto.|De slechtste band is {0} procent versleten.
I need more laps to plan the stop.|Necesito más vueltas para planear la parada.|Il me faut plus de tours pour prévoir l'arrêt.|Mi servono altri giri per pianificare la sosta.|Preciso de mais voltas para planejar a parada.|Ik heb meer ronden nodig om de stop te plannen.
Tyres should make it to the end.|Los neumáticos deberían llegar al final.|Les pneus devraient tenir jusqu'au bout.|Le gomme dovrebbero arrivare alla fine.|Os pneus devem chegar até o fim.|De banden halen het einde wel.
No stop needed for wear.|No hace falta parar por desgaste.|Pas besoin d'arrêt pour l'usure.|Nessuna sosta necessaria per l'usura.|Não precisa parar por desgaste.|Voor slijtage hoef je niet te stoppen.
Worst tyre is {0} percent worn, hottest is {1} degrees.|El peor neumático está gastado al {0} por ciento, el más caliente a {1} grados.|Le pire pneu est usé à {0} pour cent, le plus chaud est à {1} degrés.|La gomma peggiore è consumata al {0} per cento, la più calda è a {1} gradi.|O pior pneu está {0} por cento gasto, o mais quente a {1} graus.|De slechtste band is {0} procent versleten, de heetste is {1} graden.
{0} percent a lap.|{0} por ciento por vuelta.|{0} pour cent par tour.|{0} per cento al giro.|{0} por cento por volta.|{0} procent per ronde.
{0} doesn't give me gaps.|{0} no me da las distancias.|{0} ne me donne pas les écarts.|{0} non mi dà i distacchi.|{0} não me dá as distâncias.|{0} geeft mij geen afstanden.
{0} doesn't give me a forecast.|{0} no me da previsión del tiempo.|{0} ne me donne pas de prévisions météo.|{0} non mi dà previsioni meteo.|{0} não me dá previsão do tempo.|{0} geeft mij geen weersverwachting.
{0} doesn't tell me how worn the tyres are.|{0} no me dice cuánto se han gastado los neumáticos.|{0} ne me dit pas à quel point les pneus sont usés.|{0} non mi dice quanto sono consumate le gomme.|{0} não me diz quanto os pneus gastaram.|{0} vertelt mij niet hoe versleten de banden zijn.
{0} doesn't tell me how much fuel you have.|{0} no me dice cuánto combustible tienes.|{0} ne me dit pas combien de carburant il te reste.|{0} non mi dice quanto carburante hai.|{0} não me diz quanto combustível você tem.|{0} vertelt mij niet hoeveel brandstof je hebt.
{0} doesn't tell me about damage.|{0} no me informa de los daños.|{0} ne me donne pas les dégâts.|{0} non mi segnala i danni.|{0} não me informa os danos.|{0} vertelt mij niets over schade.
The hottest tyre is {0} degrees.|El neumático más caliente está a {0} grados.|Le pneu le plus chaud est à {0} degrés.|La gomma più calda è a {0} gradi.|O pneu mais quente está a {0} graus.|De heetste band is {0} graden.
It's {0} right now.|Ahora mismo: {0}.|En ce moment : {0}.|In questo momento: {0}.|Neste momento: {0}.|Op dit moment: {0}.
You can stop until lap {0}.|Puedes parar hasta la vuelta {0}.|Tu peux t'arrêter jusqu'au tour {0}.|Puoi fermarti fino al giro {0}.|Você pode parar até a volta {0}.|Je kunt stoppen tot ronde {0}.
I don't know your position here.|Aquí no sé tu posición.|Je ne connais pas ta position ici.|Qui non conosco la tua posizione.|Aqui não sei a sua posição.|Ik weet je positie hier niet.
We have damage: {0}.|Tenemos daños: {0}.|On a des dégâts : {0}.|Abbiamo danni: {0}.|Temos danos: {0}.|We hebben schade: {0}.
We have {0}.|Tenemos {0}.|On a {0}.|Abbiamo {0}.|Temos {0}.|We hebben {0}.
No damage, car looks good.|Sin daños, el coche está bien.|Pas de dégâts, la voiture va bien.|Nessun danno, la macchina è a posto.|Sem danos, o carro está bem.|Geen schade, de auto ziet er goed uit.
It's {0}, no rain forecast.|Cielo: {0}, sin lluvia prevista.|Ciel : {0}, pas de pluie prévue.|Cielo: {0}, niente pioggia prevista.|Céu: {0}, sem previsão de chuva.|Weer: {0}, geen regen verwacht.
I don't get weather data here.|Aquí no recibo datos del tiempo.|Je n'ai pas la météo ici.|Qui non ho dati meteo.|Aqui não recebo dados do tempo.|Ik krijg hier geen weergegevens.
P{0} of {1}.|P{0} de {1}.|P{0} sur {1}.|P{0} su {1}.|P{0} de {1}.|P{0} van {1}.
Last lap was {0}.|La última vuelta fue {0}.|Dernier tour en {0}.|L'ultimo giro è stato {0}.|A última volta foi {0}.|Je vorige ronde was {0}.
No lap time yet.|Aún no hay tiempo de vuelta.|Pas encore de temps au tour.|Ancora nessun tempo sul giro.|Ainda sem tempo de volta.|Nog geen rondetijd.
Lap {0}.|Vuelta {0}.|Tour {0}.|Giro {0}.|Volta {0}.|Ronde {0}.
Say again?|¿Puedes repetir?|Tu peux répéter ?|Puoi ripetere?|Pode repetir?|Wat zei je?
I can do fuel, tyres, gaps, pit stops, damage, weather, position, laps, corners and setup.|Puedo ayudarte con combustible, neumáticos, distancias, paradas, daños, clima, posición, vueltas, curvas y reglajes.|Je peux t'aider sur le carburant, les pneus, les écarts, les arrêts, les dégâts, la météo, la position, les tours, les virages et les réglages.|Posso aiutarti con carburante, gomme, distacchi, soste, danni, meteo, posizione, giri, curve e assetto.|Posso ajudar com combustível, pneus, distâncias, paradas, danos, clima, posição, voltas, curvas e acerto.|Ik kan je helpen met brandstof, banden, afstanden, pitstops, schade, weer, positie, ronden, bochten en afstelling.
Try {0}.|Prueba esto: {0}.|Essaie ceci : {0}.|Prova così: {0}.|Tente isto: {0}.|Probeer dit: {0}.
I need {0} more clean lap with this setup before I change anything.|Necesito {0} vuelta limpia más con estos reglajes antes de cambiar nada.|Il me faut encore {0} tour propre avec ces réglages avant de changer quoi que ce soit.|Mi serve ancora {0} giro pulito con questo assetto prima di cambiare qualcosa.|Preciso de mais {0} volta limpa com este acerto antes de mudar algo.|Ik heb nog {0} schone ronde met deze afstelling nodig voordat ik iets verander.
I need {0} more clean laps with this setup before I change anything.|Necesito {0} vueltas limpias más con estos reglajes antes de cambiar nada.|Il me faut encore {0} tours propres avec ces réglages avant de changer quoi que ce soit.|Mi servono ancora {0} giri puliti con questo assetto prima di cambiare qualcosa.|Preciso de mais {0} voltas limpas com este acerto antes de mudar algo.|Ik heb nog {0} schone ronden met deze afstelling nodig voordat ik iets verander.
The setup suits you.|Los reglajes te van bien.|Les réglages te vont bien.|L'assetto ti si addice.|O acerto combina com você.|De afstelling past bij je.
I'd leave it alone.|Yo no lo tocaría.|Je n'y toucherais pas.|Io non lo toccherei.|Eu não mexeria.|Ik zou er niets aan doen.
Your last setup change made you {0} seconds a lap slower.|Tu último cambio de reglajes te hizo {0} segundos más lento por vuelta.|Ton dernier réglage t'a fait perdre {0} seconde par tour.|L'ultima modifica ti ha fatto perdere {0} secondi al giro.|Sua última mudança deixou você {0} segundos mais lento por volta.|Je laatste wijziging maakte je {0} seconden per ronde langzamer.
Your last setup change made you {0} seconds a lap faster.|Tu último cambio de reglajes te hizo {0} segundos más rápido por vuelta.|Ton dernier réglage t'a fait gagner {0} seconde par tour.|L'ultima modifica ti ha fatto guadagnare {0} secondi al giro.|Sua última mudança deixou você {0} segundos mais rápido por volta.|Je laatste wijziging maakte je {0} seconden per ronde sneller.
Your last setup change made no real difference.|Tu último cambio de reglajes no cambió casi nada.|Ton dernier réglage n'a rien changé de notable.|L'ultima modifica non ha fatto una vera differenza.|Sua última mudança não fez diferença.|Je laatste wijziging maakte geen echt verschil.
You lock the fronts for {0} seconds a lap.|Bloqueas los delanteros {0} segundos por vuelta.|Tu bloques l'avant {0} secondes par tour.|Blocchi le anteriori per {0} secondi al giro.|Você trava os dianteiros por {0} segundos por volta.|Je voorwielen blokkeren {0} seconden per ronde.
Brake hard at first, then ease off as you turn in.|Frena fuerte al principio y suelta al girar.|Freine fort au début, puis relâche en tournant.|Frena forte all'inizio, poi rilascia mentre sterzi.|Freie forte no início e alivie ao virar.|Rem eerst hard en laat de rem rustig los terwijl je instuurt.
You spin the rears for {0} seconds a lap.|Patinas con los traseros {0} segundos por vuelta.|Tu fais patiner l'arrière {0} secondes par tour.|Fai pattinare le posteriori per {0} secondi al giro.|Você patina os traseiros por {0} segundos por volta.|Je achterwielen spinnen {0} seconden per ronde.
Squeeze the throttle and shift up a little earlier out of slow corners.|Acelera con suavidad y sube de marcha un poco antes al salir de curvas lentas.|Accélère en douceur et passe le rapport un peu plus tôt en sortie de virage lent.|Accelera con dolcezza e cambia marcia un po' prima in uscita dalle curve lente.|Acelere com suavidade e suba a marcha um pouco antes ao sair de curvas lentas.|Geef rustig gas en schakel iets eerder op uit langzame bochten.
You roll without throttle or brake for {0} seconds a lap.|Ruedas sin acelerar ni frenar {0} segundos por vuelta.|Tu roules sans accélérer ni freiner {0} secondes par tour.|Vai senza gas né freno per {0} secondi al giro.|Você anda sem acelerar nem frear por {0} segundos por volta.|Je rolt {0} seconden per ronde zonder gas of rem.
Brake a bit later, then go straight back to the throttle.|Frena un poco más tarde y vuelve enseguida al gas.|Freine un peu plus tard, puis remets tout de suite les gaz.|Frena un po' più tardi, poi torna subito sul gas.|Freie um pouco mais tarde e volte logo ao acelerador.|Rem iets later en ga dan meteen weer op het gas.
{0}, {1} off your best.|{0}, a {1} de tu mejor vuelta.|{0}, à {1} de ton meilleur tour.|{0}, a {1} dal tuo miglior giro.|{0}, a {1} da sua melhor volta.|{0}, {1} boven je beste.
{0}, but that lap doesn't count.|{0}, pero esa vuelta no cuenta.|{0}, mais ce tour ne compte pas.|{0}, ma quel giro non conta.|{0}, mas essa volta não vale.|{0}, maar die ronde telt niet.
New personal best, {0}, {1} faster than before.|Nuevo récord personal, {0}, {1} más rápido que antes.|Nouveau record personnel, {0}, {1} plus rapide qu'avant.|Nuovo record personale, {0}, {1} più veloce di prima.|Novo recorde pessoal, {0}, {1} mais rápido que antes.|Nieuw persoonlijk record, {0}, {1} sneller dan eerst.
{0} off your personal best.|A {0} de tu récord personal.|À {0} de ton record personnel.|A {0} dal tuo record personale.|A {0} do seu recorde pessoal.|{0} boven je persoonlijk record.
That beats your rival.|Con eso superas a tu rival.|Tu bats ton rival.|Così batti il tuo rivale.|Com isso você supera seu rival.|Daarmee versla je je rivaal.
{0} behind your rival.|A {0} de tu rival.|À {0} de ton rival.|A {0} dal tuo rivale.|A {0} do seu rival.|{0} achter je rivaal.
{0} ahead of your rival.|Vas {0} por delante de tu rival.|Tu as {0} d'avance sur ton rival.|Sei {0} davanti al tuo rivale.|Você está {0} à frente do seu rival.|{0} voor je rivaal.
{0} off P{1}, {2} off P1.|A {0} de P{1}, a {2} de P1.|À {0} de P{1}, à {2} de P1.|A {0} da P{1}, a {2} da P1.|A {0} de P{1}, a {2} de P1.|{0} achter P{1}, {2} achter P1.
{0} off P{1}.|A {0} de P{1}.|À {0} de P{1}.|A {0} da P{1}.|A {0} de P{1}.|{0} achter P{1}.
You're the fastest so far.|Eres el más rápido por ahora.|Tu es le plus rapide pour l'instant.|Sei il più veloce per ora.|Você é o mais rápido até agora.|Je bent tot nu toe de snelste.
Radio check, {0}.|Prueba de radio, {0}.|Test radio, {0}.|Prova radio, {0}.|Teste de rádio, {0}.|Radiocheck, {0}.
Red flag.|Bandera roja.|Drapeau rouge.|Bandiera rossa.|Bandeira vermelha.|Rode vlag.
Slow down and come back to the pits.|Reduce y vuelve a boxes.|Ralentis et rentre aux stands.|Rallenta e torna ai box.|Reduza e volte para os boxes.|Ga langzamer en kom terug naar de pits.
You have the fastest lap of the race.|Tienes la vuelta rápida de la carrera.|Tu as le meilleur tour en course.|Hai il giro veloce della gara.|Você tem a volta mais rápida da corrida.|Je hebt de snelste ronde van de race.
{0} has the fastest lap, {1}.|{0} tiene la vuelta rápida, {1}.|{0} a le meilleur tour, {1}.|{0} ha il giro veloce, {1}.|{0} tem a volta mais rápida, {1}.|{0} heeft de snelste ronde, {1}.
{0} is out of the race.|{0} está fuera de la carrera.|{0} est hors course.|{0} è fuori dalla gara.|{0} está fora da corrida.|{0} ligt uit de race.
Your reaction at the start was {0} seconds.|Tu reacción en la salida fue de {0} segundos.|Ta réaction au départ : {0} secondes.|La tua reazione al via è stata di {0} secondi.|Sua reação na largada foi de {0} segundos.|Je reactie bij de start was {0} seconden.
Your personal best here is {0}.|Tu récord personal aquí es {0}.|Ton record personnel ici est {0}.|Il tuo record personale qui è {0}.|Seu recorde pessoal aqui é {0}.|Je persoonlijk record hier is {0}.
Okay, I'll only tell you the important things.|Vale, solo te diré lo importante.|D'accord, je ne dirai que l'essentiel.|Va bene, ti dirò solo le cose importanti.|Certo, só vou falar o que for importante.|Oké, ik zeg alleen nog wat belangrijk is.
Okay, I'm back.|Vale, aquí estoy otra vez.|D'accord, je suis de retour.|Va bene, sono di nuovo qui.|Certo, estou de volta.|Oké, ik ben er weer.
I haven't said anything yet.|Todavía no he dicho nada.|Je n'ai encore rien dit.|Non ho ancora detto niente.|Eu ainda não disse nada.|Ik heb nog niets gezegd.
I don't have a time to compare with yet.|Aún no tengo un tiempo para comparar.|Je n'ai pas encore de temps à comparer.|Non ho ancora un tempo da confrontare.|Ainda não tenho um tempo para comparar.|Ik heb nog geen tijd om mee te vergelijken.
You're in the drop zone.|Estás en zona de eliminación.|Tu es dans la zone d'élimination.|Sei in zona eliminazione.|Você está na zona de eliminação.|Je zit in de afvalzone.
P{0} is the last safe place.|P{0} es el último puesto seguro.|P{0} est la dernière place qualifiée.|P{0} è l'ultimo posto sicuro.|P{0} é a última posição segura.|P{0} is de laatste veilige plek.
{0} minutes left.|Quedan {0} minutos.|Il reste {0} minutes.|Mancano {0} minuti.|Faltam {0} minutos.|Nog {0} minuten.
{0} second[/s] left.|[Queda un segundo/Quedan {0} segundos].|Il reste [une seconde/{0} secondes].|[Manca un secondo/Mancano {0} secondi].|[Falta um segundo/Faltam {0} segundos].|Nog [een seconde/{0} seconden].
The clock runs out on this lap.|El tiempo se acaba en esta vuelta.|Le chrono se termine pendant ce tour.|Il tempo scade in questo giro.|O tempo acaba nesta volta.|De tijd loopt af in deze ronde.
Make it count.|Aprovéchala.|Profites-en.|Sfruttalo bene.|Aproveite.|Maak er wat van.
This lap won't count.|Esta vuelta no contará.|Ce tour ne comptera pas.|Questo giro non conterà.|Esta volta não vai valer.|Deze ronde telt niet.
Out lap.|Vuelta de salida.|Tour de sortie.|Giro di uscita.|Volta de saída.|Opwarmronde.
Warm up the tyres and find some space.|Calienta los neumáticos y busca espacio.|Chauffe les pneus et trouve de l'espace.|Scalda le gomme e trova spazio.|Aqueça os pneus e encontre espaço.|Warm de banden op en zoek ruimte.
Flying lap coming up.|Ahora viene la vuelta rápida.|Le tour lancé arrive.|Arriva il giro lanciato.|Agora vem a volta rápida.|Nu komt je snelle ronde.
Push.|Aprieta.|Attaque.|Spingi.|Acelere.|Vol ervoor.
{0} sector, {1} faster.|{0} sector, {1} más rápido.|{0} secteur, {1} plus rapide.|{0} settore, {1} più veloce.|{0} setor, {1} mais rápido.|{0} sector, {1} sneller.
{0} sector, {1} slower.|{0} sector, {1} más lento.|{0} secteur, {1} plus lent.|{0} settore, {1} più lento.|{0} setor, {1} mais lento.|{0} sector, {1} langzamer.
{0} sector, same as your best.|{0} sector, igual que tu mejor vuelta.|{0} secteur, comme ton meilleur tour.|{0} settore, come il tuo miglior giro.|{0} setor, igual à sua melhor volta.|{0} sector, gelijk aan je beste.
Best lap is {0}.|La mejor vuelta es {0}.|Meilleur tour en {0}.|Il miglior giro è {0}.|A melhor volta é {0}.|De beste ronde is {0}.
There's no stop to plan in this session.|En esta sesión no hay parada que planear.|Pas d'arrêt à prévoir dans cette séance.|In questa sessione non c'è una sosta da pianificare.|Não há parada para planejar nesta sessão.|In deze sessie is er geen stop te plannen.
Fuel doesn't matter in time trial.|El combustible no importa en contrarreloj.|Le carburant ne compte pas en contre-la-montre.|Il carburante non conta nella prova a tempo.|O combustível não importa no contrarrelógio.|Brandstof maakt niet uit in de tijdrit.
Your review is ready.|El análisis está listo.|L'analyse est prête.|L'analisi è pronta.|A análise está pronta.|Je analyse staat klaar.
Pull the brake trigger hard at first, then ease off as you turn in.|Aprieta fuerte el gatillo del freno al principio y suéltalo al girar.|Appuie fort sur la gâchette de frein au début, puis relâche en tournant.|Premi forte il grilletto del freno all'inizio, poi rilascia mentre sterzi.|Aperte forte o gatilho do freio no início e alivie ao virar.|Druk de remtrekker eerst hard in en laat hem rustig los terwijl je instuurt.
Let go of the brake key before you turn in.|Suelta la tecla del freno antes de girar.|Relâche la touche de frein avant de tourner.|Lascia il tasto del freno prima di sterzare.|Solte a tecla do freio antes de virar.|Laat de remtoets los voordat je instuurt.
Pull the throttle trigger slowly and shift up a little earlier out of slow corners.|Aprieta el gatillo del acelerador poco a poco y sube de marcha un poco antes al salir de curvas lentas.|Appuie doucement sur la gâchette d'accélérateur et passe le rapport un peu plus tôt en sortie de virage lent.|Premi piano il grilletto del gas e cambia marcia un po' prima in uscita dalle curve lente.|Aperte o gatilho do acelerador devagar e suba a marcha um pouco antes ao sair de curvas lentas.|Druk de gastrekker rustig in en schakel iets eerder op uit langzame bochten.
Tap the throttle key and shift up a little earlier out of slow corners.|Da toques a la tecla del acelerador y sube de marcha un poco antes al salir de curvas lentas.|Donne de petits coups sur la touche d'accélérateur et passe le rapport un peu plus tôt en sortie de virage lent.|Dai piccoli tocchi al tasto del gas e cambia marcia un po' prima in uscita dalle curve lente.|Dê toques na tecla do acelerador e suba a marcha um pouco antes ao sair de curvas lentas.|Tik op de gastoets en schakel iets eerder op uit langzame bochten.
Good job, {0}.|Buen trabajo, {0}.|Beau travail, {0}.|Bel lavoro, {0}.|Bom trabalho, {0}.|Goed gedaan, {0}.
P{0}.|P{0}.|P{0}.|P{0}.|P{0}.|P{0}.
{0} at {1}.|{0} en {1}.|{0} à {1}.|{0} a {1}.|{0} em {1}.|{0} op {1}.
"""

# Things that fill the gaps in a sentence. They may have gaps of their own.
WORDS = """
race|carrera|course|gara|corrida|race
qualifying|clasificación|qualifications|qualifica|classificação|kwalificatie
practice|práctica|essais|prove|treino|training
First|Primer|Premier|Primo|Primeiro|Eerste
Second|Segundo|Deuxième|Secondo|Segundo|Tweede
time trial|contrarreloj|contre-la-montre|prova a tempo|contrarrelógio|tijdrit
other|sesión|séance|sessione|sessão|sessie
unknown|desconocido|inconnu|sconosciuto|desconhecido|onbekend
front left|delantero izquierdo|avant gauche|anteriore sinistra|dianteiro esquerdo|linksvoor
front right|delantero derecho|avant droit|anteriore destra|dianteiro direito|rechtsvoor
rear left|trasero izquierdo|arrière gauche|posteriore sinistra|traseiro esquerdo|linksachter
rear right|trasero derecho|arrière droit|posteriore destra|traseiro direito|rechtsachter
number {0}|el número {0}|le numéro {0}|il numero {0}|o número {0}|nummer {0}
{0} damage|daños: {0}|des dégâts : {0}|danni: {0}|danos: {0}|schade: {0}
front left wing|alerón delantero izquierdo|aileron avant gauche|ala anteriore sinistra|asa dianteira esquerda|linker voorvleugel
front right wing|alerón delantero derecho|aileron avant droit|ala anteriore destra|asa dianteira direita|rechter voorvleugel
rear wing|alerón trasero|aileron arrière|ala posteriore|asa traseira|achtervleugel
floor|suelo|fond plat|fondo|assoalho|vloer
diffuser|difusor|diffuseur|diffusore|difusor|diffusor
sidepod|pontón|ponton|pancia laterale|lateral do carro|sidepod
gearbox|caja de cambios|boîte de vitesses|cambio|câmbio|versnellingsbak
engine|motor|moteur|motore|motor|motor
DRS fault|fallo de DRS|panne de DRS|guasto al DRS|falha no DRS|een DRS-storing
ERS fault|fallo de ERS|panne d'ERS|guasto all'ERS|falha no ERS|een ERS-storing
front|parte delantera|avant|parte anteriore|parte dianteira|voorkant
rear|parte trasera|arrière|parte posteriore|parte traseira|achterkant
left side|lado izquierdo|côté gauche|lato sinistro|lado esquerdo|linkerkant
right side|lado derecho|côté droit|lato destro|lado direito|rechterkant
centre|centro|centre|centro|centro|midden
clear|despejado|dégagé|sereno|limpo|helder
dry|seco|sec|asciutto|seco|droog
light cloud|algo nublado|peu nuageux|poco nuvoloso|poucas nuvens|licht bewolkt
overcast|nublado|couvert|coperto|nublado|bewolkt
light rain|lluvia débil|pluie légère|pioggia leggera|chuva fraca|lichte regen
heavy rain|lluvia fuerte|forte pluie|pioggia forte|chuva forte|zware regen
storm|tormenta|orage|temporale|tempestade|onweer
kilos|kilos|kilos|chili|quilos|kilo
litres|litros|litres|litri|litros|liter
percent|por ciento|pour cent|per cento|por cento|procent
aero|aerodinámica|aérodynamique|aerodinamica|aerodinâmica|aerodynamica
suspension|suspensión|suspension|sospensioni|suspensão|ophanging
{0} from {1} to {2}|{0} de {1} a {2}|{0} de {1} à {2}|{0} da {1} a {2}|{0} de {1} para {2}|{0} van {1} naar {2}
braked {0} m too late|frenaste {0} m demasiado tarde|freiné {0} m trop tard|hai frenato {0} m troppo tardi|freou {0} m tarde demais|{0} m te laat geremd
braked {0} m earlier|frenaste {0} m antes|freiné {0} m plus tôt|hai frenato {0} m prima|freou {0} m antes|{0} m eerder geremd
{0} slower in the middle|{0} más lento en el centro|{0} plus lent au milieu|{0} più lento a centro curva|{0} mais lento no meio|{0} langzamer in het midden
on full throttle {0} m later|a fondo {0} m más tarde|à fond {0} m plus tard|gas pieno {0} m dopo|pé no fundo {0} m depois|{0} m later vol gas
brake {0} m later|frena {0} m más tarde|freine {0} m plus tard|frena {0} m più tardi|freie {0} m mais tarde|rem {0} m later
brake {0} m earlier|frena {0} m antes|freine {0} m plus tôt|frena {0} m prima|freie {0} m antes|rem {0} m eerder
get on the throttle earlier|acelera antes|accélère plus tôt|accelera prima|acelere antes|ga eerder op het gas
carry more speed through the middle|lleva más velocidad en el centro|garde plus de vitesse au milieu|porta più velocità a centro curva|leve mais velocidade no meio|neem meer snelheid mee door het midden
still slow from the corner before|aún lento desde la curva anterior|encore lent depuis le virage précédent|ancora lento dalla curva precedente|ainda lento desde a curva anterior|nog langzaam door de vorige bocht
Front wing|Alerón delantero|Aileron avant|Ala anteriore|Asa dianteira|Voorvleugel
Rear wing|Alerón trasero|Aileron arrière|Ala posteriore|Asa traseira|Achtervleugel
Differential on throttle|Diferencial con gas|Différentiel à l'accélération|Differenziale in accelerazione|Diferencial com acelerador|Differentieel met gas
Differential off throttle|Diferencial sin gas|Différentiel au lâcher|Differenziale in rilascio|Diferencial sem acelerador|Differentieel zonder gas
Engine braking|Freno motor|Frein moteur|Freno motore|Freio motor|Motorrem
Front camber|Caída delantera|Carrossage avant|Campanatura anteriore|Cambagem dianteira|Camber voor
Rear camber|Caída trasera|Carrossage arrière|Campanatura posteriore|Cambagem traseira|Camber achter
Front toe|Convergencia delantera|Pincement avant|Convergenza anteriore|Convergência dianteira|Toespoor voor
Rear toe|Convergencia trasera|Pincement arrière|Convergenza posteriore|Convergência traseira|Toespoor achter
Front suspension|Suspensión delantera|Suspension avant|Sospensione anteriore|Suspensão dianteira|Voorvering
Rear suspension|Suspensión trasera|Suspension arrière|Sospensione posteriore|Suspensão traseira|Achtervering
Front anti-roll bar|Barra estabilizadora delantera|Barre antiroulis avant|Barra antirollio anteriore|Barra estabilizadora dianteira|Stabilisatorstang voor
Rear anti-roll bar|Barra estabilizadora trasera|Barre antiroulis arrière|Barra antirollio posteriore|Barra estabilizadora traseira|Stabilisatorstang achter
Front ride height|Altura delantera|Hauteur avant|Altezza anteriore|Altura dianteira|Rijhoogte voor
Rear ride height|Altura trasera|Hauteur arrière|Altezza posteriore|Altura traseira|Rijhoogte achter
Brake pressure|Presión de frenos|Pression des freins|Pressione dei freni|Pressão dos freios|Remdruk
Front brake bias|Reparto de frenada delantero|Répartition de freinage avant|Ripartizione di frenata anteriore|Distribuição de freio dianteira|Remverdeling voor
Front right tyre|Neumático delantero derecho|Pneu avant droit|Gomma anteriore destra|Pneu dianteiro direito|Band rechtsvoor
Front left tyre|Neumático delantero izquierdo|Pneu avant gauche|Gomma anteriore sinistra|Pneu dianteiro esquerdo|Band linksvoor
Rear right tyre|Neumático trasero derecho|Pneu arrière droit|Gomma posteriore destra|Pneu traseiro direito|Band rechtsachter
Rear left tyre|Neumático trasero izquierdo|Pneu arrière gauche|Gomma posteriore sinistra|Pneu traseiro esquerdo|Band linksachter
"""

AND = {"es": " y ", "fr": " et ", "it": " e ", "pt": " e ", "nl": " en "}

# How symbols on screen are said out loud.
UNITS = {"en": ("kilometres an hour", "miles an hour", "metres"), "es": ("kilómetros por hora", "millas por hora", "metros"),
         "fr": ("kilomètres heure", "miles à l'heure", "mètres"), "it": ("chilometri orari", "miglia orarie", "metri"),
         "pt": ("quilômetros por hora", "milhas por hora", "metros"), "nl": ("kilometer per uur", "mijl per uur", "meter")}
# Racing words are English, and the Dutch voices read them as Dutch. So for the ear only, they're written the way they sound.
SOUNDS_LIKE = {"nl": {"virtual": "vurtjoewel", "safety car": "seefti kar", "race": "rees", "RaceRoom": "Rees Roem", "radiocheck": "radio-tsjek",
                      "intermediates": "intermiediejets", "tyres": "taaiers", "full wets": "foel wets", "pushen": "poesjen",
                      "drive-through": "draaif-troe", "stop-and-go": "stop-en-go", "sidepod": "saaidpot", "Silverstone": "Silverstoon", "setup": "settup", "ERS": "E R S"}}

# Words a driver may use (without accents), and the English word the built-in answers listen for.
HEARD = {
    "es": {"attack": r"atac\w*|adelantar\w*|adelanto", "defend": r"defend\w*|defiend\w*", "setup": r"setup|reglajes?|configuracion|ajustes?", "understeer": r"subvira\w*", "oversteer": r"sobrevira\w*",
           "faster": r"rapido|mejor(?:ar|o)|estilo", "corner": r"pierdo|perdiendo|perder|gano|ganando|curvas?|fren\w+|acelera\w*",
           "fuel": r"combustible|gasolina", "box": r"box|boxes|pits?|parar|parada|estrategia",
           "tyres": r"neumaticos?|ruedas?|gomas?|desgaste", "gap": r"distancia|diferencia|delante|detras",
           "damage": r"danos?|aleron|roto", "weather": r"clima", "wet": r"lluvia|llover|llueve|mojado",
           "position": r"posicion|puesto", "record": r"mejor vuelta|record", "rival": r"rival|pole", "laps": r"vueltas?", "last": r"ultima", "time": r"tiempo",
           "left": r"quedan?|faltan?", "change": r"cambia\w*|pon|ponme|quiero|dame|monta",
           "soft": r"bland[oa]s?|suaves?", "medium": r"medi[oa]s?", "hard": r"dur[oa]s?", "inter": r"intermedi[oa]s?",
           "start": r"salida", "radio": r"radio",
           "should": r"debo|deberia|cuando|cuales|que|cual|como|si|no|estan?"},
    "fr": {"attack": r"attaqu\w*|depass\w*|doubl\w*", "defend": r"defend\w*", "setup": r"setup|reglages?", "understeer": r"sous ?vir\w*", "oversteer": r"sur ?vir\w*",
           "faster": r"vite|rapide|ameliorer|progresser|style", "corner": r"perds?|perdu|gagne\w*|virages?|frein\w*|accelera\w*",
           "fuel": r"carburant|essence", "box": r"box|stands?|arret\w*|strategie",
           "tyres": r"pneus?|gommes?|usure", "gap": r"ecarts?|devant|derriere", "damage": r"degats?|dommages?|aileron|casse",
           "weather": r"meteo", "wet": r"pluie|pleuvoir|pleut", "position": r"position|place", "record": r"meilleur\w*|record", "rival": r"rival|pole", "laps": r"tours?",
           "last": r"dernier", "time": r"temps", "left": r"reste\w*",
           "change": r"change\w*|mets|mettre|monte|veux|donne\w*|passe", "soft": r"tendres?", "medium": r"mediums?",
           "hard": r"dure?s?", "inter": r"inter\w*",
           "start": r"depart", "radio": r"radio",
           "should": r"dois|devrais|quand|quels?|quelles?|comment|pourquoi|si|pas|est|sont"},
    "it": {"attack": r"attacc\w*|sorpass\w*|superar\w*", "defend": r"difend\w*", "setup": r"setup|assetto", "understeer": r"sottosterz\w*", "oversteer": r"sovrasterz\w*",
           "faster": r"veloc[ei]|migliorare|stile", "corner": r"perdo|perdendo|guadagn\w*|curv[ae]|fren\w+|accelera\w*",
           "fuel": r"carburante|benzina", "box": r"box|pit|sosta|fermar\w*|strategia",
           "tyres": r"gomm[ae]|pneumatic[oi]|usura", "gap": r"distacc\w*|davanti|dietro", "damage": r"dann[oi]|ala|rott[oa]",
           "weather": r"meteo", "wet": r"pioggia|piove\w*|bagnato", "position": r"posizione", "record": r"miglior\w*|record", "rival": r"rivale|pole", "laps": r"gir[oi]",
           "last": r"ultimo", "time": r"tempo", "left": r"mancano|restano|rimangono",
           "change": r"cambia\w*|mett[ie]\w*|monta\w*|voglio|passa", "soft": r"morbid\w+", "medium": r"medi[ae]",
           "hard": r"dur[ae]", "inter": r"intermedi[ae]?",
           "start": r"partenza", "radio": r"radio",
           "should": r"devo|dovrei|quando|quali|quale|come|perche|se|non|sono"},
    "pt": {"attack": r"atac\w*|ataque|ultrapass\w*", "defend": r"defend\w*", "setup": r"setup|acerto|ajustes?|configuracao", "understeer": r"subester\w*", "oversteer": r"sobre ?ester\w*",
           "faster": r"rapido|melhorar|estilo", "corner": r"perco|perdendo|perder|ganh\w*|curvas?|fre[ia]\w*|acelera\w*",
           "fuel": r"combustivel|gasolina", "box": r"box|boxes|pit|parar|parada|estrategia", "tyres": r"pneus?|desgaste",
           "gap": r"distancia|diferenca|frente|atras", "damage": r"danos?|asa|quebr\w*", "weather": r"clima|previsao",
           "wet": r"chuva|chover|chovendo|molhado", "position": r"posicao", "record": r"melhor volta|recorde", "rival": r"rival|pole", "laps": r"voltas?", "last": r"ultima",
           "time": r"tempo", "left": r"faltam?|restam?|restantes", "change": r"troca\w*|muda\w*|coloca\w*|quero|poe",
           "soft": r"maci[oa]s?|leves?", "medium": r"medios?", "hard": r"duros?", "inter": r"intermediarios?",
           "start": r"largada", "radio": r"radio",
           "should": r"devo|deveria|quando|quais|qual|como|se|nao|estao"},
    "nl": {"attack": r"aanval\w*|aanvallen|inhalen|val aan", "defend": r"verdedig\w*", "setup": r"setup|set up|afstelling|afstellen|instelling\w*", "understeer": r"onderst\w*|understeer", "oversteer": r"overst\w*|oversteer",
           "faster": r"sneller|verbeter\w*|rijstijl|stijl", "corner": r"verlies|verlie[sz]\w*|win|bocht\w*|rem\w*|gas",
           "fuel": r"brandstof|benzine|fuel", "box": r"box\w*|pits?|pitstop\w*|stop\w*|strategie|binnen\w*",
           "tyres": r"band|banden|slijtage", "gap": r"afstand\w*|verschil|gat|wie|achter(?: mij| me)?|voor (?:mij|me)",
           "damage": r"schade|vleugel|kapot|beschadig\w*", "weather": r"weer|weerbericht|weer\w*verwachting|voorspelling", "wet": r"regen\w*|nat",
           "position": r"positie|plek|plaats|hoeveelste", "record": r"beste|record|snelste", "rival": r"rivaal|pole",
           "laps": r"ronde[ns]?|rondje\w*|rondetijd", "last": r"laatste?|vorige", "time": r"tijd|rondetijd", "left": r"nog|over|resterend\w*",
           "change": r"wissel\w*|verander\w*|zet\w*|doe|geef|wil|monteer|pak", "soft": r"softs?|zachte?", "medium": r"mediums?",
           "hard": r"hards?|harde?", "inter": r"inters?|intermediates?", "start": r"start", "radio": r"radio\w*",
           "should": r"moet|wanneer|welke?|hoe|wat|als|niet|zijn|zal"},
}


# Short orders for the engineer himself, without accents. Only when that's all you say. "Shut up" isn't one: it sounds like "setup".
COMMANDS = {
    "en": {"repeat": r"say (?:that |it )?again|repeat(?: that| it)?|what did you say", "quiet": r"(?:be |stay |keep )?quiet|stop talking|silence|leave me alone",
           "chat": r"yes|yeah|yep|no|nope|ok(?:ay)?|thanks?(?: you)?(?: mate)?|copy(?: that)?|good job|nice(?: one)?|hello|hi|hey",
           "talk": r"(?:you can )?(?:talk|speak)(?: to me)?(?: again)?|keep me posted"},
    "es": {"repeat": r"repite(?:lo|melo)?|repetir|otra vez|que has dicho|que dijiste", "quiet": r"silencio|callate|calla|dejame en paz",
           "chat": r"si|no|vale|ok|gracias|recibido|hola|bien",
           "talk": r"(?:ya )?puedes hablar|hablame|habla(?: conmigo)?"},
    "fr": {"repeat": r"repete|repetez|encore une fois|qu ?est ce que tu as dit|tu as dit quoi", "quiet": r"silence|tais toi|chut|laisse moi tranquille",
           "chat": r"oui|non|d accord|ok|merci|recu|bonjour|salut",
           "talk": r"tu peux parler|parle(?: moi)?"},
    "it": {"repeat": r"ripeti(?:lo)?|puoi ripetere|cosa hai detto|ancora una volta", "quiet": r"silenzio|zitto|stai zitto|lasciami in pace",
           "chat": r"si|no|va bene|ok|grazie|ricevuto|ciao",
           "talk": r"puoi parlare|parla(?:mi)?"},
    "pt": {"repeat": r"repete|repita|pode repetir|de novo|o que voce disse", "quiet": r"silencio|quieto|fica quieto|cala a boca|me deixa em paz",
           "chat": r"sim|nao|ta bom|ok|obrigad[oa]|copiado|oi",
           "talk": r"pode falar|fala(?: comigo)?"},
    "nl": {"repeat": r"zeg (?:dat|het) (?:nog (?:eens|een keer)|opnieuw)|herhaal(?: dat| het)?|nog (?:eens|een keer)|wat zei je",
           "quiet": r"(?:wees |blijf )?stil|stilte|hou je mond|niet praten|stop met praten|laat me met rust",
           "chat": r"ja|nee|oke|ok|bedankt|dank je(?: wel)?|dankjewel|begrepen|top|hoi|hallo|goed gedaan",
           "talk": r"(?:je mag )?(?:weer )?praten|[bp][lr]aa?t weer|praat(?: maar)?(?: weer)?(?: met me| tegen me)?|zeg weer alles"},
}


# What drivers ask. When the free text makes no sense, the one that sounds the most like it is used. See Ears.guess.
QUESTIONS = {
    "en": ("Weather.", "Weather update.", "What's the weather?", "Setup.", "Set up.", "My setup.", "Radio check.", "How was my start?",
           "Fuel.", "How's my fuel?", "Tyres.", "Tires.", "How are my tyres?", "How are my tires?", "Gaps.", "What's the gap?", "Who's behind me?",
           "Who's ahead?", "Should I attack?", "Should I defend?", "Can I overtake?", "Pit stop.", "Should I box?", "Pit window.", "Box.", "Damage.", "Do I have damage?", "Corners.",
           "Where am I losing time?", "Laps left.", "How many laps left?", "Position.", "What position am I in?", "Last lap time.",
           "What's my best lap?", "Be quiet.", "Say that again.", "Repeat.", "Talk to me.", "Change tyres to soft.",
           "Change tyres to medium.", "Change tyres to hard."),
    "es": ("El clima.", "¿Cómo está el clima?", "¿Va a llover?", "Reglajes.", "Setup.", "Prueba de radio.", "¿Cómo fue mi salida?",
           "Combustible.", "¿Cómo voy de combustible?", "Neumáticos.", "¿Cómo están mis neumáticos?", "¿Cuál es la distancia?",
           "¿Quién va detrás?", "¿Quién va delante?", "¿Ataco?", "¿Defiendo?", "¿Cuándo entro a boxes?", "Parada en boxes.", "Daños.", "¿Tengo daños?", "Curvas.",
           "¿Dónde pierdo tiempo?", "¿Cuántas vueltas quedan?", "Mi posición.", "Última vuelta.", "¿Cuál es mi mejor vuelta?", "Silencio.",
           "Repite.", "Háblame.", "Cambia a neumáticos blandos.", "Cambia a neumáticos medios.", "Cambia a neumáticos duros."),
    "fr": ("La météo.", "Quelle est la météo ?", "Est-ce qu'il va pleuvoir ?", "Réglages.", "Setup.", "Test radio.",
           "Comment était mon départ ?", "Carburant.", "Combien de carburant ?", "Les pneus.", "Comment sont mes pneus ?", "Quel est l'écart ?",
           "Qui est derrière ?", "Qui est devant ?", "J'attaque ?", "Je défends ?", "Quand est-ce que je m'arrête ?", "Arrêt aux stands.", "Dégâts.",
           "Est-ce que j'ai des dégâts ?", "Les virages.", "Où est-ce que je perds du temps ?", "Combien de tours il reste ?", "Ma position.",
           "Mon dernier tour.", "Mon meilleur tour ?", "Silence.", "Répète.", "Parle-moi.", "Mets les pneus tendres.", "Mets les pneus médiums.",
           "Mets les pneus durs."),
    "it": ("Il meteo.", "Com'è il meteo?", "Pioverà?", "Assetto.", "Setup.", "Prova radio.", "Com'è andata la partenza?", "Carburante.",
           "Quanto carburante ho?", "Le gomme.", "Come sono le gomme?", "Qual è il distacco?", "Chi c'è dietro?", "Chi c'è davanti?", "Attacco?", "Mi difendo?",
           "Quando mi fermo ai box?", "Pit stop.", "Danni.", "Ho dei danni?", "Le curve.", "Dove perdo tempo?", "Quanti giri mancano?",
           "La mia posizione.", "Ultimo giro.", "Il mio miglior giro?", "Silenzio.", "Ripeti.", "Parlami.", "Metti le gomme morbide.",
           "Metti le gomme medie.", "Metti le gomme dure."),
    "pt": ("O clima.", "Como está o clima?", "Vai chover?", "Acerto.", "Setup.", "Teste de rádio.", "Como foi minha largada?", "Combustível.",
           "Quanto combustível eu tenho?", "Os pneus.", "Como estão meus pneus?", "Qual é a distância?", "Quem está atrás?",
           "Quem está na frente?", "Eu ataco?", "Eu defendo?", "Quando eu paro no box?", "Parada no box.", "Danos.", "Eu tenho danos?", "As curvas.",
           "Onde eu perco tempo?", "Quantas voltas faltam?", "Minha posição.", "Última volta.", "Qual é minha melhor volta?", "Silêncio.",
           "Repete.", "Fala comigo.", "Troca para pneus macios.", "Troca para pneus médios.", "Troca para pneus duros."),
    "nl": ("Het weer.", "Hoe is het weer?", "Gaat het regenen?", "Afstelling.", "Setup.", "Radiocheck.", "Hoe was mijn start?", "Brandstof.",
           "Hoeveel brandstof heb ik?", "Banden.", "Hoe zijn mijn banden?", "Wat is de afstand?", "Wie zit er achter me?", "Wie zit er voor me?", "Moet ik aanvallen?", "Moet ik verdedigen?",
           "Pitstop.", "Wanneer moet ik stoppen?", "Moet ik naar binnen?", "Schade.", "Heb ik schade?", "Bochten.", "Waar verlies ik tijd?",
           "Hoeveel ronden nog?", "Mijn positie.", "Laatste ronde.", "Wat is mijn beste ronde?", "Wees stil.", "Herhaal dat.", "Praat weer.",
           "Wissel naar softs.", "Wissel naar mediums.", "Wissel naar hards."),
}


def command(question, lang):
    """repeat, quiet, talk or chat, if that's all the driver said."""
    said = re.sub(r"^(?:ok(?:ay)?|hey|please) | (?:please|por favor|s il te plait|per favore|alsjeblieft|now|nu)$", "", plain(question))
    return next((name for name, heard in COMMANDS[lang].items() if re.fullmatch(heard, said)), None)


def _table(text):
    """[(pattern for the English, {language: replacement})]"""
    rows = []
    for line in text.strip().splitlines():
        english, *others = line.split("|")
        pattern = re.sub(r"\\\[(.*?)/(.*?)\\\]", r"(?:\1|\2)", re.escape(english))
        pattern = re.sub(r"\\\{\d\\\}", "(.+?)", pattern)
        rows.append((re.compile(pattern, re.IGNORECASE), dict(zip(ORDER, others, strict=True))))
    return sorted(rows, key=lambda row: row[0].groups > 0)      # exact sentences before ones with gaps


_SENTENCES, _WORDS = _table(SENTENCES), _table(WORDS)
_PHRASES = {phrase: {lang: GAME_PHRASES[lang][tyre] for lang in ORDER} for tyre, phrase in GAME_PHRASES["en"].items()}


def _fill(rows, text, lang):
    for pattern, others in rows:
        if found := pattern.fullmatch(text):
            part = r"\1" if found.groups()[:1] == ("1",) else r"\2"
            return re.sub(r"\[(.*?)/(.*?)\]", part, others[lang]).format(*(_word(g, lang) for g in found.groups()))
    return None


def _word(text, lang):
    if text in _PHRASES:
        return _PHRASES[text][lang]
    done = _fill(_WORDS, text, lang)
    if done is None:
        for split, join in ((", ", ", "), (" and ", AND[lang])):
            if split in text:
                return join.join(_word(part, lang) for part in text.split(split))
        return text                                  # a number, a name or a track
    return done


def translate(text, lang):
    if lang == "en":
        return text
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        done = _fill(_SENTENCES, sentence, lang)
        if done is None and re.search(r"[A-Za-z]{2}", sentence):
            print(f"[language] No {lang} for: {sentence}")
        done = done or sentence
        out.append(done[0].upper() + done[1:])
    return " ".join(out)


def plain(text):
    """Lower case, without accents or punctuation."""
    text = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", text))


def keywords(question, lang):
    """The question as English keywords, for the built-in answers."""
    if lang == "en":
        return re.sub(r"\bset[ -]up\b", "setup", question, flags=re.IGNORECASE)
    said = plain(question)
    return " ".join(word for word, heard in HEARD[lang].items() if re.search(rf"\b(?:{heard})\b", said))


def spoken(text, lang="en"):
    """Turn on-screen text into what a person would say: 1:05.4 becomes "1 oh 5.4"."""
    text = re.sub(r"\b(\d+):0(\d\.\d)", r"\1 oh \2" if lang == "en" else r"\1 0 \2", text)
    text = re.sub(r"\b(\d+):(\d\d\.\d)", r"\1 \2", text)
    text = re.sub(r"\bP(\d+)", r"P \1", text)
    kmh, mph, metres = UNITS[lang]
    text = re.sub(r"(\d) m\b", rf"\1 {metres}", text.replace("km/h", kmh).replace("mph", mph))
    for word, sound in SOUNDS_LIKE.get(lang, {}).items():
        text = re.sub(rf"\b{word}\b", sound, text, flags=re.IGNORECASE)
    return text if lang == "en" else re.sub(r"(\d)\.(\d)", r"\1,\2", text)

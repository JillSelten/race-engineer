"""The radio in other languages. The rest of the code speaks English; this turns it into the driver's language.

Whole sentences are matched and replaced, so a new English sentence needs a line here too.
"""
import re
import unicodedata

LANGUAGES = {"en": "English", "es": "Español", "fr": "Français", "it": "Italiano", "pt": "Português"}
ENGLISH_NAMES = {"en": "English", "es": "Spanish", "fr": "French", "it": "Italian", "pt": "Brazilian Portuguese"}
ORDER = ("es", "fr", "it", "pt")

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

# English | Spanish | French | Italian | Portuguese. {0}, {1} and {2} are filled in, and translated if they are in WORDS.
# The first line that fits is used, so a longer one goes before a shorter one it could be mistaken for.
# [one/more] depends on {0}: the first part is for exactly 1. In the English either part fits.
SENTENCES = """
Radio check.|Prueba de radio.|Test radio.|Prova radio.|Teste de rádio.
I'm with you.|Estoy contigo.|Je suis avec toi.|Sono con te.|Estou com você.
Nice, {0}, that's your best so far.|Bien, {0}, tu mejor vuelta hasta ahora.|Bien, {0}, ton meilleur tour jusqu'ici.|Bene, {0}, il tuo miglior giro finora.|Boa, {0}, sua melhor volta até agora.
That was a {0}.|Vuelta en {0}.|Tour en {0}.|Giro in {0}.|Volta em {0}.
You're past number {0}.|Has pasado al número {0}.|Tu as passé le numéro {0}.|Hai passato il numero {0}.|Você passou o número {0}.
You're past {0}.|Has pasado a {0}.|Tu as passé {0}.|Hai passato {0}.|Você passou {0}.
{0} got past you.|{0} te ha pasado.|{0} t'a passé.|{0} ti ha passato.|{0} passou você.
You're P{0}.|Vas P{0}.|Tu es P{0}.|Sei P{0}.|Você está em P{0}.
{0} to the car ahead, {1} to the one behind.|{0} con el de delante, {1} con el de detrás.|{0} sur la voiture devant, {1} sur celle de derrière.|{0} da quello davanti, {1} su quello dietro.|{0} para o carro da frente, {1} para o de trás.
{0} is {1} seconds ahead.|{0} va {1} segundos por delante.|{0} est {1} secondes devant.|{0} è {1} secondi davanti.|{0} está {1} segundos à frente.
{0} is {1} seconds behind.|{0} va {1} segundos por detrás.|{0} est {1} secondes derrière.|{0} è {1} secondi dietro.|{0} está {1} segundos atrás.
{0} is right behind you.|{0} está justo detrás de ti.|{0} est juste derrière toi.|{0} è proprio dietro di te.|{0} está logo atrás de você.
Nobody ahead.|Nadie delante.|Personne devant.|Nessuno davanti.|Ninguém na frente.
Nobody behind.|Nadie detrás.|Personne derrière.|Nessuno dietro.|Ninguém atrás.
{0} to the car behind.|{0} con el de detrás.|{0} sur celle de derrière.|{0} su quello dietro.|{0} para o de trás.
{0} to the car ahead.|{0} con el de delante.|{0} sur la voiture devant.|{0} da quello davanti.|{0} para o carro da frente.
{0} to the one behind.|{0} con el de detrás.|{0} sur celle de derrière.|{0} su quello dietro.|{0} para o de trás.
Last lap.|Última vuelta.|Dernier tour.|Ultimo giro.|Última volta.
Bring it home.|Tráelo a casa.|Ramène-la à la maison.|Portala a casa.|Traz para casa.
{0} laps to go.|Quedan {0} vueltas.|Encore {0} tours.|Mancano {0} giri.|Faltam {0} voltas.
Fuel is short by {0} lap[/s].|Falta combustible para [una vuelta/{0} vueltas].|Il manque [un tour/{0} tours] de carburant.|Manca carburante per [un giro/{0} giri].|Falta combustível para [uma volta/{0} voltas].
Lift and coast.|Levanta antes de frenar.|Lève le pied avant de freiner.|Alza il piede prima di frenare.|Tire o pé antes de frear.
Fuel is good, {0} laps in hand.|Bien de combustible, sobran {0} vueltas.|Carburant bon, {0} tours d'avance.|Carburante a posto, {0} giri di margine.|Combustível bom, sobram {0} voltas.
You can push.|Puedes apretar.|Tu peux attaquer.|Puoi spingere.|Pode acelerar.
Tyres have less than a lap left.|A los neumáticos les queda menos de una vuelta.|Il reste moins d'un tour dans les pneus.|Le gomme hanno ancora meno di un giro.|Os pneus têm menos de uma volta.
Tyres have about {0} lap[/s] left in them.|A los neumáticos les [queda más o menos una vuelta/quedan unas {0} vueltas].|Il reste environ [un tour/{0} tours] dans les pneus.|Le gomme hanno ancora circa [un giro/{0} giri].|Os pneus têm mais [ou menos uma volta/umas {0} voltas].
Tyres have about {0} lap[/s] left.|A los neumáticos les [queda más o menos una vuelta/quedan unas {0} vueltas].|Il reste environ [un tour/{0} tours] dans les pneus.|Le gomme hanno ancora circa [un giro/{0} giri].|Os pneus têm mais [ou menos uma volta/umas {0} voltas].
Plan to box soon.|Prepárate para parar pronto.|Prépare-toi à rentrer bientôt.|Preparati a rientrare presto.|Prepare-se para parar em breve.
Box before then.|Entra en boxes antes.|Rentre avant.|Rientra prima.|Pare antes disso.
Fuel for less than two laps.|Combustible para menos de dos vueltas.|Moins de deux tours de carburant.|Carburante per meno di due giri.|Combustível para menos de duas voltas.
Come in soon.|Entra pronto.|Rentre bientôt.|Rientra presto.|Volte logo.
Chequered flag.|Bandera a cuadros.|Drapeau à damier.|Bandiera a scacchi.|Bandeira quadriculada.
Good job.|Buen trabajo.|Bon travail.|Ottimo lavoro.|Bom trabalho.
Safety car, safety car.|Safety car, safety car.|Safety car, safety car.|Safety car, safety car.|Safety car, safety car.
Virtual safety car, virtual safety car.|Safety car virtual, safety car virtual.|Safety car virtuelle, safety car virtuelle.|Virtual safety car, virtual safety car.|Safety car virtual, safety car virtual.
Mind your delta.|Respeta el delta.|Respecte ton delta.|Rispetta il delta.|Respeite o delta.
This could be a cheap stop.|Podría ser una parada barata.|Ça peut être un arrêt pas cher.|Può essere una sosta economica.|Pode ser uma parada barata.
Consider boxing.|Piensa en parar.|Pense à rentrer.|Pensa a rientrare.|Pense em parar.
Safety car ending.|Se retira el safety car.|La safety car va rentrer.|La safety car sta per rientrare.|O safety car vai sair.
Virtual safety car ending.|Termina el safety car virtual.|Fin de la safety car virtuelle.|Fine della virtual safety car.|Fim do safety car virtual.
Get ready to go.|Prepárate para salir.|Prépare-toi à repartir.|Preparati a ripartire.|Prepare-se para acelerar.
Yellow flag, be careful.|Bandera amarilla, cuidado.|Drapeau jaune, attention.|Bandiera gialla, attenzione.|Bandeira amarela, cuidado.
Blue flag, let them by.|Bandera azul, déjale pasar.|Drapeau bleu, laisse passer.|Bandiera blu, lascia passare.|Bandeira azul, deixe passar.
Black flag.|Bandera negra.|Drapeau noir.|Bandiera nera.|Bandeira preta.
We're out of this one.|Estamos fuera de esta.|C'est fini pour nous.|Per noi è finita.|Estamos fora desta.
We have a penalty.|Tenemos una sanción.|On a une pénalité.|Abbiamo una penalità.|Temos uma punição.
Penalty.|Sanción.|Pénalité.|Penalità.|Punição.
{0} second[/s] in total.|[Un segundo/{0} segundos] en total.|[Une seconde/{0} secondes] au total.|[Un secondo/{0} secondi] in totale.|[Um segundo/{0} segundos] no total.
Track limits.|Límites de pista.|Limites de piste.|Limiti della pista.|Limites de pista.
That's {0} warning[/s].|Llevas [un aviso/{0} avisos].|Ça fait [un avertissement/{0} avertissements].|[Primo avvertimento/Avvertimenti: {0}].|[É o primeiro aviso/Já são {0} avisos].
The plan is to box on lap {0}, lap {1} at the latest.|El plan es entrar en la vuelta {0}, como tarde en la {1}.|Le plan, c'est de rentrer au tour {0}, au plus tard au tour {1}.|Il piano è rientrare al giro {0}, al più tardi al giro {1}.|O plano é parar na volta {0}, no máximo na volta {1}.
The plan is to box on lap {0}.|El plan es entrar en la vuelta {0}.|Le plan, c'est de rentrer au tour {0}.|Il piano è rientrare al giro {0}.|O plano é parar na volta {0}.
Pit window opens next lap.|La ventana de parada se abre en la próxima vuelta.|La fenêtre d'arrêt s'ouvre au prochain tour.|La finestra per la sosta si apre al prossimo giro.|A janela de parada abre na próxima volta.
The pit window is open.|La ventana de parada está abierta.|La fenêtre d'arrêt est ouverte.|La finestra per la sosta è aperta.|A janela de parada está aberta.
Last lap of the pit window.|Última vuelta de la ventana de parada.|Dernier tour de la fenêtre d'arrêt.|Ultimo giro della finestra per la sosta.|Última volta da janela de parada.
You'd come out around P{0}.|Saldrías más o menos P{0}.|Tu ressortirais vers P{0}.|Usciresti più o meno in P{0}.|Você voltaria mais ou menos em P{0}.
Box, box.|Box, box.|Box, box.|Box, box.|Box, box.
You're out in P{0}.|Sales P{0}.|Tu ressors P{0}.|Sei uscito in P{0}.|Você saiu em P{0}.
The stop took {0} seconds.|La parada duró {0} segundos.|L'arrêt a duré {0} secondes.|La sosta è durata {0} secondi.|A parada levou {0} segundos.
You have a drive-through penalty.|Tienes que cumplir un drive-through.|Tu as un drive-through à faire.|Hai un drive-through da scontare.|Você tem um drive-through para cumprir.
You have a stop-go penalty.|Tienes que cumplir un stop and go.|Tu as un stop and go à faire.|Hai uno stop and go da scontare.|Você tem um stop and go para cumprir.
You still have a penalty to serve.|Aún tienes una sanción por cumplir.|Tu as encore une pénalité à purger.|Hai ancora una penalità da scontare.|Você ainda tem uma punição para cumprir.
Come through the pits to serve it.|Pasa por boxes para cumplirla.|Passe par les stands pour la purger.|Passa dai box per scontarla.|Passe pelos boxes para cumprir.
Tyres are finished.|Los neumáticos están acabados.|Les pneus sont finis.|Le gomme sono finite.|Os pneus acabaram.
Box this lap, box, box.|Entra esta vuelta, box, box.|Rentre ce tour, box, box.|Rientra in questo giro, box, box.|Pare nesta volta, box, box.
Tyres are getting worn, {0} is the worst at {1} percent.|Los neumáticos se gastan, el peor es {0} con un {1} por ciento.|Les pneus s'usent, le pire est {0} à {1} pour cent.|Le gomme si consumano, la peggiore è {0} al {1} per cento.|Os pneus estão gastando, o pior é {0} com {1} por cento.
Fronts are overheating.|Los delanteros se sobrecalientan.|Les pneus avant surchauffent.|Le anteriori si surriscaldano.|Os dianteiros estão superaquecendo.
Rears are overheating.|Los traseros se sobrecalientan.|Les pneus arrière surchauffent.|Le posteriori si surriscaldano.|Os traseiros estão superaquecendo.
Ease off a little.|Afloja un poco.|Lève un peu le pied.|Alza un po' il ritmo.|Alivie um pouco.
Rain expected in about {0} minute[/s].|Lluvia en [más o menos un minuto/unos {0} minutos].|Pluie dans environ [une minute/{0} minutes].|Pioggia tra circa [un minuto/{0} minuti].|Chuva em cerca de [um minuto/{0} minutos].
Rain expected very soon.|Lluvia muy pronto.|Pluie très bientôt.|Pioggia a momenti.|Chuva muito em breve.
It's raining.|Está lloviendo.|Il pleut.|Piove.|Está chovendo.
Think about intermediates.|Piensa en los intermedios.|Pense aux intermédiaires.|Pensa alle intermedie.|Pense nos intermediários.
Good job, that's P{0}.|Buen trabajo, ya eres P{0}.|Bien joué, tu es P{0}.|Ottimo, sei P{0}.|Bom trabalho, agora é P{0}.
We've dropped to P{0}.|Hemos caído a P{0}.|On est descendu à P{0}.|Siamo scesi in P{0}.|Caímos para P{0}.
Head down.|Concéntrate.|Reste concentré.|Testa bassa.|Foco.
Car left.|Coche a la izquierda.|Voiture à gauche.|Auto a sinistra.|Carro à esquerda.
Car right.|Coche a la derecha.|Voiture à droite.|Auto a destra.|Carro à direita.
Three wide, you're in the middle.|Tres en paralelo, vas en medio.|Trois voitures côte à côte, tu es au milieu.|Tre affiancati, sei in mezzo.|Três lado a lado, você está no meio.
Clear.|Libre.|C'est libre.|Libero.|Livre.
Clear left.|Izquierda libre.|Libre à gauche.|Libero a sinistra.|Esquerda livre.
Clear right.|Derecha libre.|Libre à droite.|Libero a destra.|Direita livre.
Fast car behind.|Coche rápido detrás.|Voiture rapide derrière.|Auto veloce dietro.|Carro rápido atrás.
Fast car behind, on your left.|Coche rápido detrás, por la izquierda.|Voiture rapide derrière, à gauche.|Auto veloce dietro, a sinistra.|Carro rápido atrás, pela esquerda.
Fast car behind, on your right.|Coche rápido detrás, por la derecha.|Voiture rapide derrière, à droite.|Auto veloce dietro, a destra.|Carro rápido atrás, pela direita.
Car behind is within a second.|El de detrás está a menos de un segundo.|La voiture derrière est à moins d'une seconde.|Quello dietro è a meno di un secondo.|O carro de trás está a menos de um segundo.
Overtake available.|Puedes adelantar.|Dépassement disponible.|Sorpasso disponibile.|Ultrapassagem disponível.
I've got a setup idea for you.|Tengo una idea para los reglajes.|J'ai une idée de réglage pour toi.|Ho un'idea per l'assetto.|Tenho uma ideia de acerto para você.
Have a look when you're back in the garage.|Mírala cuando vuelvas al garaje.|Regarde-la quand tu seras au garage.|Guardala quando torni ai box.|Dê uma olhada quando voltar à garagem.
Your race review is ready.|El análisis de tu carrera está listo.|L'analyse de ta course est prête.|L'analisi della tua gara è pronta.|A análise da sua corrida está pronta.
Box this lap for softs, you're doing a great job.|Entra esta vuelta por blandos, lo estás haciendo genial.|Rentre ce tour pour des tendres, tu fais du super boulot.|Rientra in questo giro per le morbide, stai andando alla grande.|Pare nesta volta para os macios, você está indo muito bem.
Next corner, {0}.|Próxima curva, {0}.|Prochain virage, {0}.|Prossima curva, {0}.|Próxima curva, {0}.
Corner after this one, {0}.|La curva después de esta, {0}.|Le virage d'après, {0}.|La curva dopo questa, {0}.|A curva depois desta, {0}.
Corner {0}, {1}.|Curva {0}, {1}.|Virage {0}, {1}.|Curva {0}, {1}.|Curva {0}, {1}.
That's better.|Eso está mejor.|C'est mieux.|Così va meglio.|Assim está melhor.
You found {0} seconds where I coached you.|Has ganado {0} segundos donde te aconsejé.|Tu as gagné {0} seconde là où je t'ai conseillé.|Hai guadagnato {0} secondi dove ti ho consigliato.|Você ganhou {0} segundos onde eu orientei.
Sorry, I lost that one.|Perdona, no te he entendido.|Désolé, je n'ai pas compris.|Scusa, non ho capito.|Desculpe, não entendi.
Ask me again.|Pregúntame otra vez.|Redemande-moi.|Chiedimelo di nuovo.|Pergunte de novo.
I need a couple of clean laps before I can compare corners.|Necesito un par de vueltas limpias para comparar curvas.|Il me faut quelques tours propres pour comparer les virages.|Mi servono un paio di giri puliti per confrontare le curve.|Preciso de algumas voltas limpas para comparar as curvas.
You're very consistent.|Eres muy constante.|Tu es très régulier.|Sei molto costante.|Você está muito constante.
No corner stands out.|Ninguna curva destaca.|Aucun virage ne ressort.|Nessuna curva spicca.|Nenhuma curva se destaca.
You lose the most in corner {0}, {1} seconds a lap.|Donde más pierdes es en la curva {0}, {1} segundos por vuelta.|C'est au virage {0} que tu perds le plus, {1} seconde par tour.|Perdi di più alla curva {0}, {1} secondi al giro.|Você perde mais na curva {0}, {1} segundos por volta.
You lose a little in corner {0}.|Pierdes un poco en la curva {0}.|Tu perds un peu au virage {0}.|Perdi qualcosa alla curva {0}.|Você perde um pouco na curva {0}.
Compared with your best lap: {0}.|Comparado con tu mejor vuelta: {0}.|Par rapport à ton meilleur tour : {0}.|Rispetto al tuo miglior giro: {0}.|Comparado com sua melhor volta: {0}.
I have no telemetry yet.|Todavía no tengo telemetría.|Je n'ai pas encore de télémétrie.|Non ho ancora la telemetria.|Ainda não tenho telemetria.
Get out on track and I'll pick you up.|Sal a pista y te sigo.|Va en piste et je te suis.|Vai in pista e ti seguo.|Vá para a pista e eu acompanho você.
I can't change tyres in {0}.|No puedo cambiar neumáticos en {0}.|Je ne peux pas changer les pneus dans {0}.|Non posso cambiare le gomme in {0}.|Não posso trocar pneus no {0}.
Pick them in the pit menu when you stop.|Elígelos en el menú de boxes al parar.|Choisis-les dans le menu des stands à l'arrêt.|Sceglile nel menu dei box quando ti fermi.|Escolha no menu dos boxes quando parar.
Copy.|Recibido.|Reçu.|Ricevuto.|Copiado.
Loud and clear.|Alto y claro.|Cinq sur cinq.|Forte e chiaro.|Alto e claro.
I didn't see your start.|No vi tu salida.|Je n'ai pas vu ton départ.|Non ho visto la tua partenza.|Não vi sua largada.
That one's for the game, so check the pit menu shows it.|Eso es para el juego, mira que salga en el menú de boxes.|Ça, c'est pour le jeu, vérifie le menu des stands.|Quello è per il gioco, controlla il menu dei box.|Esse é para o jogo, confira no menu dos boxes.
I can't set that myself.|Yo no puedo cambiarlo.|Je ne peux pas le faire moi-même.|Non posso farlo io.|Eu não consigo mudar isso.
Tell the game: {0}.|Dile al juego: {0}.|Dis au jeu : {0}.|Di' al gioco: {0}.|Diga ao jogo: {0}.
I can only work on setups in F1 24 and F1 25.|Solo puedo trabajar los reglajes en F1 24 y F1 25.|Je ne peux travailler les réglages que dans F1 24 et F1 25.|Posso lavorare sull'assetto solo in F1 24 e F1 25.|Só posso trabalhar no acerto no F1 24 e no F1 25.
{0} {1} in the tank.|{0} {1} en el depósito.|{0} {1} dans le réservoir.|{0} {1} nel serbatoio.|{0} {1} no tanque.
I need a full lap to work out the range.|Necesito una vuelta completa para calcular.|Il me faut un tour complet pour calculer.|Mi serve un giro completo per calcolare.|Preciso de uma volta completa para calcular.
Fuel for {0} lap[/s].|Combustible para [una vuelta/{0} vueltas].|Du carburant pour [un tour/{0} tours].|Carburante per [un giro/{0} giri].|Combustível para [uma volta/{0} voltas].
Fuel for {0} lap[/s], just enough.|Combustible para [una vuelta/{0} vueltas], lo justo.|Du carburant pour [un tour/{0} tours], juste ce qu'il faut.|Carburante per [un giro/{0} giri], giusto quanto serve.|Combustível para [uma volta/{0} voltas], na conta certa.
Fuel for {0} lap[/s], {1} more than we need.|Combustible para [una vuelta/{0} vueltas], {1} más de lo necesario.|Du carburant pour [un tour/{0} tours], {1} de plus que nécessaire.|Carburante per [un giro/{0} giri], {1} più del necessario.|Combustível para [uma volta/{0} voltas], {1} a mais que o necessário.
Fuel for {0} lap[/s], {1} short.|Combustible para [una vuelta/{0} vueltas], faltan {1}.|Du carburant pour [un tour/{0} tours], il en manque {1}.|Carburante per [un giro/{0} giri], ne mancano {1}.|Combustível para [uma volta/{0} voltas], faltam {1}.
Worst tyre is {0} percent worn.|El peor neumático está gastado al {0} por ciento.|Le pire pneu est usé à {0} pour cent.|La gomma peggiore è consumata al {0} per cento.|O pior pneu está {0} por cento gasto.
I need more laps to plan the stop.|Necesito más vueltas para planear la parada.|Il me faut plus de tours pour prévoir l'arrêt.|Mi servono altri giri per pianificare la sosta.|Preciso de mais voltas para planejar a parada.
Tyres should make it to the end.|Los neumáticos deberían llegar al final.|Les pneus devraient tenir jusqu'au bout.|Le gomme dovrebbero arrivare alla fine.|Os pneus devem chegar até o fim.
No stop needed for wear.|No hace falta parar por desgaste.|Pas besoin d'arrêt pour l'usure.|Nessuna sosta necessaria per l'usura.|Não precisa parar por desgaste.
Worst tyre is {0} percent worn, hottest is {1} degrees.|El peor neumático está gastado al {0} por ciento, el más caliente a {1} grados.|Le pire pneu est usé à {0} pour cent, le plus chaud est à {1} degrés.|La gomma peggiore è consumata al {0} per cento, la più calda è a {1} gradi.|O pior pneu está {0} por cento gasto, o mais quente a {1} graus.
{0} percent a lap.|{0} por ciento por vuelta.|{0} pour cent par tour.|{0} per cento al giro.|{0} por cento por volta.
{0} doesn't give me gaps.|{0} no me da las distancias.|{0} ne me donne pas les écarts.|{0} non mi dà i distacchi.|{0} não me dá as distâncias.
{0} doesn't give me a forecast.|{0} no me da previsión del tiempo.|{0} ne me donne pas de prévisions météo.|{0} non mi dà previsioni meteo.|{0} não me dá previsão do tempo.
{0} doesn't tell me how worn the tyres are.|{0} no me dice cuánto se han gastado los neumáticos.|{0} ne me dit pas à quel point les pneus sont usés.|{0} non mi dice quanto sono consumate le gomme.|{0} não me diz quanto os pneus gastaram.
{0} doesn't tell me how much fuel you have.|{0} no me dice cuánto combustible tienes.|{0} ne me dit pas combien de carburant il te reste.|{0} non mi dice quanto carburante hai.|{0} não me diz quanto combustível você tem.
{0} doesn't tell me about damage.|{0} no me informa de los daños.|{0} ne me donne pas les dégâts.|{0} non mi segnala i danni.|{0} não me informa os danos.
The hottest tyre is {0} degrees.|El neumático más caliente está a {0} grados.|Le pneu le plus chaud est à {0} degrés.|La gomma più calda è a {0} gradi.|O pneu mais quente está a {0} graus.
It's {0} right now.|Ahora mismo: {0}.|En ce moment : {0}.|In questo momento: {0}.|Neste momento: {0}.
You can stop until lap {0}.|Puedes parar hasta la vuelta {0}.|Tu peux t'arrêter jusqu'au tour {0}.|Puoi fermarti fino al giro {0}.|Você pode parar até a volta {0}.
I don't know your position here.|Aquí no sé tu posición.|Je ne connais pas ta position ici.|Qui non conosco la tua posizione.|Aqui não sei a sua posição.
We have damage: {0}.|Tenemos daños: {0}.|On a des dégâts : {0}.|Abbiamo danni: {0}.|Temos danos: {0}.
We have {0}.|Tenemos {0}.|On a {0}.|Abbiamo {0}.|Temos {0}.
No damage, car looks good.|Sin daños, el coche está bien.|Pas de dégâts, la voiture va bien.|Nessun danno, la macchina è a posto.|Sem danos, o carro está bem.
It's {0}, no rain forecast.|Cielo: {0}, sin lluvia prevista.|Ciel : {0}, pas de pluie prévue.|Cielo: {0}, niente pioggia prevista.|Céu: {0}, sem previsão de chuva.
I don't get weather data here.|Aquí no recibo datos del tiempo.|Je n'ai pas la météo ici.|Qui non ho dati meteo.|Aqui não recebo dados do tempo.
P{0} of {1}.|P{0} de {1}.|P{0} sur {1}.|P{0} su {1}.|P{0} de {1}.
Last lap was {0}.|La última vuelta fue {0}.|Dernier tour en {0}.|L'ultimo giro è stato {0}.|A última volta foi {0}.
No lap time yet.|Aún no hay tiempo de vuelta.|Pas encore de temps au tour.|Ancora nessun tempo sul giro.|Ainda sem tempo de volta.
Lap {0}.|Vuelta {0}.|Tour {0}.|Giro {0}.|Volta {0}.
Say again?|¿Puedes repetir?|Tu peux répéter ?|Puoi ripetere?|Pode repetir?
I can do fuel, tyres, gaps, pit stops, damage, weather, position, laps, corners and setup.|Puedo ayudarte con combustible, neumáticos, distancias, paradas, daños, clima, posición, vueltas, curvas y reglajes.|Je peux t'aider sur le carburant, les pneus, les écarts, les arrêts, les dégâts, la météo, la position, les tours, les virages et les réglages.|Posso aiutarti con carburante, gomme, distacchi, soste, danni, meteo, posizione, giri, curve e assetto.|Posso ajudar com combustível, pneus, distâncias, paradas, danos, clima, posição, voltas, curvas e acerto.
Try {0}.|Prueba esto: {0}.|Essaie ceci : {0}.|Prova così: {0}.|Tente isto: {0}.
I need {0} more clean lap with this setup before I change anything.|Necesito {0} vuelta limpia más con estos reglajes antes de cambiar nada.|Il me faut encore {0} tour propre avec ces réglages avant de changer quoi que ce soit.|Mi serve ancora {0} giro pulito con questo assetto prima di cambiare qualcosa.|Preciso de mais {0} volta limpa com este acerto antes de mudar algo.
I need {0} more clean laps with this setup before I change anything.|Necesito {0} vueltas limpias más con estos reglajes antes de cambiar nada.|Il me faut encore {0} tours propres avec ces réglages avant de changer quoi que ce soit.|Mi servono ancora {0} giri puliti con questo assetto prima di cambiare qualcosa.|Preciso de mais {0} voltas limpas com este acerto antes de mudar algo.
The setup suits you.|Los reglajes te van bien.|Les réglages te vont bien.|L'assetto ti si addice.|O acerto combina com você.
I'd leave it alone.|Yo no lo tocaría.|Je n'y toucherais pas.|Io non lo toccherei.|Eu não mexeria.
Your last setup change made you {0} seconds a lap slower.|Tu último cambio de reglajes te hizo {0} segundos más lento por vuelta.|Ton dernier réglage t'a fait perdre {0} seconde par tour.|L'ultima modifica ti ha fatto perdere {0} secondi al giro.|Sua última mudança deixou você {0} segundos mais lento por volta.
Your last setup change made you {0} seconds a lap faster.|Tu último cambio de reglajes te hizo {0} segundos más rápido por vuelta.|Ton dernier réglage t'a fait gagner {0} seconde par tour.|L'ultima modifica ti ha fatto guadagnare {0} secondi al giro.|Sua última mudança deixou você {0} segundos mais rápido por volta.
Your last setup change made no real difference.|Tu último cambio de reglajes no cambió casi nada.|Ton dernier réglage n'a rien changé de notable.|L'ultima modifica non ha fatto una vera differenza.|Sua última mudança não fez diferença.
You lock the fronts for {0} seconds a lap.|Bloqueas los delanteros {0} segundos por vuelta.|Tu bloques l'avant {0} secondes par tour.|Blocchi le anteriori per {0} secondi al giro.|Você trava os dianteiros por {0} segundos por volta.
Brake hard at first, then ease off as you turn in.|Frena fuerte al principio y suelta al girar.|Freine fort au début, puis relâche en tournant.|Frena forte all'inizio, poi rilascia mentre sterzi.|Freie forte no início e alivie ao virar.
You spin the rears for {0} seconds a lap.|Patinas con los traseros {0} segundos por vuelta.|Tu fais patiner l'arrière {0} secondes par tour.|Fai pattinare le posteriori per {0} secondi al giro.|Você patina os traseiros por {0} segundos por volta.
Squeeze the throttle and shift up a little earlier out of slow corners.|Acelera con suavidad y sube de marcha un poco antes al salir de curvas lentas.|Accélère en douceur et passe le rapport un peu plus tôt en sortie de virage lent.|Accelera con dolcezza e cambia marcia un po' prima in uscita dalle curve lente.|Acelere com suavidade e suba a marcha um pouco antes ao sair de curvas lentas.
You roll without throttle or brake for {0} seconds a lap.|Ruedas sin acelerar ni frenar {0} segundos por vuelta.|Tu roules sans accélérer ni freiner {0} secondes par tour.|Vai senza gas né freno per {0} secondi al giro.|Você anda sem acelerar nem frear por {0} segundos por volta.
Brake a bit later, then go straight back to the throttle.|Frena un poco más tarde y vuelve enseguida al gas.|Freine un peu plus tard, puis remets tout de suite les gaz.|Frena un po' più tardi, poi torna subito sul gas.|Freie um pouco mais tarde e volte logo ao acelerador.
{0}, {1} off your best.|{0}, a {1} de tu mejor vuelta.|{0}, à {1} de ton meilleur tour.|{0}, a {1} dal tuo miglior giro.|{0}, a {1} da sua melhor volta.
{0}, but that lap doesn't count.|{0}, pero esa vuelta no cuenta.|{0}, mais ce tour ne compte pas.|{0}, ma quel giro non conta.|{0}, mas essa volta não vale.
New personal best, {0}, {1} faster than before.|Nuevo récord personal, {0}, {1} más rápido que antes.|Nouveau record personnel, {0}, {1} plus rapide qu'avant.|Nuovo record personale, {0}, {1} più veloce di prima.|Novo recorde pessoal, {0}, {1} mais rápido que antes.
{0} off your personal best.|A {0} de tu récord personal.|À {0} de ton record personnel.|A {0} dal tuo record personale.|A {0} do seu recorde pessoal.
That beats your rival.|Con eso superas a tu rival.|Tu bats ton rival.|Così batti il tuo rivale.|Com isso você supera seu rival.
{0} behind your rival.|A {0} de tu rival.|À {0} de ton rival.|A {0} dal tuo rivale.|A {0} do seu rival.
{0} ahead of your rival.|Vas {0} por delante de tu rival.|Tu as {0} d'avance sur ton rival.|Sei {0} davanti al tuo rivale.|Você está {0} à frente do seu rival.
{0} off P{1}, {2} off P1.|A {0} de P{1}, a {2} de P1.|À {0} de P{1}, à {2} de P1.|A {0} da P{1}, a {2} da P1.|A {0} de P{1}, a {2} de P1.
{0} off P{1}.|A {0} de P{1}.|À {0} de P{1}.|A {0} da P{1}.|A {0} de P{1}.
You're the fastest so far.|Eres el más rápido por ahora.|Tu es le plus rapide pour l'instant.|Sei il più veloce per ora.|Você é o mais rápido até agora.
Radio check, {0}.|Prueba de radio, {0}.|Test radio, {0}.|Prova radio, {0}.|Teste de rádio, {0}.
Red flag.|Bandera roja.|Drapeau rouge.|Bandiera rossa.|Bandeira vermelha.
Slow down and come back to the pits.|Reduce y vuelve a boxes.|Ralentis et rentre aux stands.|Rallenta e torna ai box.|Reduza e volte para os boxes.
You have the fastest lap of the race.|Tienes la vuelta rápida de la carrera.|Tu as le meilleur tour en course.|Hai il giro veloce della gara.|Você tem a volta mais rápida da corrida.
{0} has the fastest lap, {1}.|{0} tiene la vuelta rápida, {1}.|{0} a le meilleur tour, {1}.|{0} ha il giro veloce, {1}.|{0} tem a volta mais rápida, {1}.
{0} is out of the race.|{0} está fuera de la carrera.|{0} est hors course.|{0} è fuori dalla gara.|{0} está fora da corrida.
Your reaction at the start was {0} seconds.|Tu reacción en la salida fue de {0} segundos.|Ta réaction au départ : {0} secondes.|La tua reazione al via è stata di {0} secondi.|Sua reação na largada foi de {0} segundos.
Your personal best here is {0}.|Tu récord personal aquí es {0}.|Ton record personnel ici est {0}.|Il tuo record personale qui è {0}.|Seu recorde pessoal aqui é {0}.
Okay, I'll only tell you the important things.|Vale, solo te diré lo importante.|D'accord, je ne dirai que l'essentiel.|Va bene, ti dirò solo le cose importanti.|Certo, só vou falar o que for importante.
Okay, I'm back.|Vale, aquí estoy otra vez.|D'accord, je suis de retour.|Va bene, sono di nuovo qui.|Certo, estou de volta.
I haven't said anything yet.|Todavía no he dicho nada.|Je n'ai encore rien dit.|Non ho ancora detto niente.|Eu ainda não disse nada.
I don't have a time to compare with yet.|Aún no tengo un tiempo para comparar.|Je n'ai pas encore de temps à comparer.|Non ho ancora un tempo da confrontare.|Ainda não tenho um tempo para comparar.
You're in the drop zone.|Estás en zona de eliminación.|Tu es dans la zone d'élimination.|Sei in zona eliminazione.|Você está na zona de eliminação.
P{0} is the last safe place.|P{0} es el último puesto seguro.|P{0} est la dernière place qualifiée.|P{0} è l'ultimo posto sicuro.|P{0} é a última posição segura.
{0} minutes left.|Quedan {0} minutos.|Il reste {0} minutes.|Mancano {0} minuti.|Faltam {0} minutos.
{0} second[/s] left.|[Queda un segundo/Quedan {0} segundos].|Il reste [une seconde/{0} secondes].|[Manca un secondo/Mancano {0} secondi].|[Falta um segundo/Faltam {0} segundos].
The clock runs out on this lap.|El tiempo se acaba en esta vuelta.|Le chrono se termine pendant ce tour.|Il tempo scade in questo giro.|O tempo acaba nesta volta.
Make it count.|Aprovéchala.|Profites-en.|Sfruttalo bene.|Aproveite.
This lap won't count.|Esta vuelta no contará.|Ce tour ne comptera pas.|Questo giro non conterà.|Esta volta não vai valer.
Out lap.|Vuelta de salida.|Tour de sortie.|Giro di uscita.|Volta de saída.
Warm up the tyres and find some space.|Calienta los neumáticos y busca espacio.|Chauffe les pneus et trouve de l'espace.|Scalda le gomme e trova spazio.|Aqueça os pneus e encontre espaço.
Flying lap coming up.|Ahora viene la vuelta rápida.|Le tour lancé arrive.|Arriva il giro lanciato.|Agora vem a volta rápida.
Push.|Aprieta.|Attaque.|Spingi.|Acelere.
{0} sector, {1} faster.|{0} sector, {1} más rápido.|{0} secteur, {1} plus rapide.|{0} settore, {1} più veloce.|{0} setor, {1} mais rápido.
{0} sector, {1} slower.|{0} sector, {1} más lento.|{0} secteur, {1} plus lent.|{0} settore, {1} più lento.|{0} setor, {1} mais lento.
{0} sector, same as your best.|{0} sector, igual que tu mejor vuelta.|{0} secteur, comme ton meilleur tour.|{0} settore, come il tuo miglior giro.|{0} setor, igual à sua melhor volta.
Best lap is {0}.|La mejor vuelta es {0}.|Meilleur tour en {0}.|Il miglior giro è {0}.|A melhor volta é {0}.
There's no stop to plan in this session.|En esta sesión no hay parada que planear.|Pas d'arrêt à prévoir dans cette séance.|In questa sessione non c'è una sosta da pianificare.|Não há parada para planejar nesta sessão.
Fuel doesn't matter in time trial.|El combustible no importa en contrarreloj.|Le carburant ne compte pas en contre-la-montre.|Il carburante non conta nella prova a tempo.|O combustível não importa no contrarrelógio.
Your review is ready.|El análisis está listo.|L'analyse est prête.|L'analisi è pronta.|A análise está pronta.
Pull the brake trigger hard at first, then ease off as you turn in.|Aprieta fuerte el gatillo del freno al principio y suéltalo al girar.|Appuie fort sur la gâchette de frein au début, puis relâche en tournant.|Premi forte il grilletto del freno all'inizio, poi rilascia mentre sterzi.|Aperte forte o gatilho do freio no início e alivie ao virar.
Let go of the brake key before you turn in.|Suelta la tecla del freno antes de girar.|Relâche la touche de frein avant de tourner.|Lascia il tasto del freno prima di sterzare.|Solte a tecla do freio antes de virar.
Pull the throttle trigger slowly and shift up a little earlier out of slow corners.|Aprieta el gatillo del acelerador poco a poco y sube de marcha un poco antes al salir de curvas lentas.|Appuie doucement sur la gâchette d'accélérateur et passe le rapport un peu plus tôt en sortie de virage lent.|Premi piano il grilletto del gas e cambia marcia un po' prima in uscita dalle curve lente.|Aperte o gatilho do acelerador devagar e suba a marcha um pouco antes ao sair de curvas lentas.
Tap the throttle key and shift up a little earlier out of slow corners.|Da toques a la tecla del acelerador y sube de marcha un poco antes al salir de curvas lentas.|Donne de petits coups sur la touche d'accélérateur et passe le rapport un peu plus tôt en sortie de virage lent.|Dai piccoli tocchi al tasto del gas e cambia marcia un po' prima in uscita dalle curve lente.|Dê toques na tecla do acelerador e suba a marcha um pouco antes ao sair de curvas lentas.
Good job, {0}.|Buen trabajo, {0}.|Beau travail, {0}.|Bel lavoro, {0}.|Bom trabalho, {0}.
P{0}.|P{0}.|P{0}.|P{0}.|P{0}.
{0} at {1}.|{0} en {1}.|{0} à {1}.|{0} a {1}.|{0} em {1}.
"""

# Things that fill the gaps in a sentence. They may have gaps of their own.
WORDS = """
race|carrera|course|gara|corrida
qualifying|clasificación|qualifications|qualifica|classificação
practice|práctica|essais|prove|treino
First|Primer|Premier|Primo|Primeiro
Second|Segundo|Deuxième|Secondo|Segundo
time trial|contrarreloj|contre-la-montre|prova a tempo|contrarrelógio
other|sesión|séance|sessione|sessão
unknown|desconocido|inconnu|sconosciuto|desconhecido
front left|delantero izquierdo|avant gauche|anteriore sinistra|dianteiro esquerdo
front right|delantero derecho|avant droit|anteriore destra|dianteiro direito
rear left|trasero izquierdo|arrière gauche|posteriore sinistra|traseiro esquerdo
rear right|trasero derecho|arrière droit|posteriore destra|traseiro direito
number {0}|el número {0}|le numéro {0}|il numero {0}|o número {0}
{0} damage|daños: {0}|des dégâts : {0}|danni: {0}|danos: {0}
front left wing|alerón delantero izquierdo|aileron avant gauche|ala anteriore sinistra|asa dianteira esquerda
front right wing|alerón delantero derecho|aileron avant droit|ala anteriore destra|asa dianteira direita
rear wing|alerón trasero|aileron arrière|ala posteriore|asa traseira
floor|suelo|fond plat|fondo|assoalho
diffuser|difusor|diffuseur|diffusore|difusor
sidepod|pontón|ponton|pancia laterale|lateral do carro
gearbox|caja de cambios|boîte de vitesses|cambio|câmbio
engine|motor|moteur|motore|motor
DRS fault|fallo de DRS|panne de DRS|guasto al DRS|falha no DRS
ERS fault|fallo de ERS|panne d'ERS|guasto all'ERS|falha no ERS
front|parte delantera|avant|parte anteriore|parte dianteira
rear|parte trasera|arrière|parte posteriore|parte traseira
left side|lado izquierdo|côté gauche|lato sinistro|lado esquerdo
right side|lado derecho|côté droit|lato destro|lado direito
centre|centro|centre|centro|centro
clear|despejado|dégagé|sereno|limpo
dry|seco|sec|asciutto|seco
light cloud|algo nublado|peu nuageux|poco nuvoloso|poucas nuvens
overcast|nublado|couvert|coperto|nublado
light rain|lluvia débil|pluie légère|pioggia leggera|chuva fraca
heavy rain|lluvia fuerte|forte pluie|pioggia forte|chuva forte
storm|tormenta|orage|temporale|tempestade
kilos|kilos|kilos|chili|quilos
litres|litros|litres|litri|litros
percent|por ciento|pour cent|per cento|por cento
aero|aerodinámica|aérodynamique|aerodinamica|aerodinâmica
suspension|suspensión|suspension|sospensioni|suspensão
{0} from {1} to {2}|{0} de {1} a {2}|{0} de {1} à {2}|{0} da {1} a {2}|{0} de {1} para {2}
braked {0} m too late|frenaste {0} m demasiado tarde|freiné {0} m trop tard|hai frenato {0} m troppo tardi|freou {0} m tarde demais
braked {0} m earlier|frenaste {0} m antes|freiné {0} m plus tôt|hai frenato {0} m prima|freou {0} m antes
{0} slower in the middle|{0} más lento en el centro|{0} plus lent au milieu|{0} più lento a centro curva|{0} mais lento no meio
on full throttle {0} m later|a fondo {0} m más tarde|à fond {0} m plus tard|gas pieno {0} m dopo|pé no fundo {0} m depois
brake {0} m later|frena {0} m más tarde|freine {0} m plus tard|frena {0} m più tardi|freie {0} m mais tarde
brake {0} m earlier|frena {0} m antes|freine {0} m plus tôt|frena {0} m prima|freie {0} m antes
get on the throttle earlier|acelera antes|accélère plus tôt|accelera prima|acelere antes
carry more speed through the middle|lleva más velocidad en el centro|garde plus de vitesse au milieu|porta più velocità a centro curva|leve mais velocidade no meio
still slow from the corner before|aún lento desde la curva anterior|encore lent depuis le virage précédent|ancora lento dalla curva precedente|ainda lento desde a curva anterior
Front wing|Alerón delantero|Aileron avant|Ala anteriore|Asa dianteira
Rear wing|Alerón trasero|Aileron arrière|Ala posteriore|Asa traseira
Differential on throttle|Diferencial con gas|Différentiel à l'accélération|Differenziale in accelerazione|Diferencial com acelerador
Differential off throttle|Diferencial sin gas|Différentiel au lâcher|Differenziale in rilascio|Diferencial sem acelerador
Engine braking|Freno motor|Frein moteur|Freno motore|Freio motor
Front camber|Caída delantera|Carrossage avant|Campanatura anteriore|Cambagem dianteira
Rear camber|Caída trasera|Carrossage arrière|Campanatura posteriore|Cambagem traseira
Front toe|Convergencia delantera|Pincement avant|Convergenza anteriore|Convergência dianteira
Rear toe|Convergencia trasera|Pincement arrière|Convergenza posteriore|Convergência traseira
Front suspension|Suspensión delantera|Suspension avant|Sospensione anteriore|Suspensão dianteira
Rear suspension|Suspensión trasera|Suspension arrière|Sospensione posteriore|Suspensão traseira
Front anti-roll bar|Barra estabilizadora delantera|Barre antiroulis avant|Barra antirollio anteriore|Barra estabilizadora dianteira
Rear anti-roll bar|Barra estabilizadora trasera|Barre antiroulis arrière|Barra antirollio posteriore|Barra estabilizadora traseira
Front ride height|Altura delantera|Hauteur avant|Altezza anteriore|Altura dianteira
Rear ride height|Altura trasera|Hauteur arrière|Altezza posteriore|Altura traseira
Brake pressure|Presión de frenos|Pression des freins|Pressione dei freni|Pressão dos freios
Front brake bias|Reparto de frenada delantero|Répartition de freinage avant|Ripartizione di frenata anteriore|Distribuição de freio dianteira
Front right tyre|Neumático delantero derecho|Pneu avant droit|Gomma anteriore destra|Pneu dianteiro direito
Front left tyre|Neumático delantero izquierdo|Pneu avant gauche|Gomma anteriore sinistra|Pneu dianteiro esquerdo
Rear right tyre|Neumático trasero derecho|Pneu arrière droit|Gomma posteriore destra|Pneu traseiro direito
Rear left tyre|Neumático trasero izquierdo|Pneu arrière gauche|Gomma posteriore sinistra|Pneu traseiro esquerdo
"""

AND = {"es": " y ", "fr": " et ", "it": " e ", "pt": " e "}

# How symbols on screen are said out loud.
UNITS = {"en": ("kilometres an hour", "miles an hour", "metres"), "es": ("kilómetros por hora", "millas por hora", "metros"),
         "fr": ("kilomètres heure", "miles à l'heure", "mètres"), "it": ("chilometri orari", "miglia orarie", "metri"),
         "pt": ("quilômetros por hora", "milhas por hora", "metros")}

# Words a driver may use (without accents), and the English word the built-in answers listen for.
HEARD = {
    "es": {"setup": r"setup|reglajes?|configuracion|ajustes?", "understeer": r"subvira\w*", "oversteer": r"sobrevira\w*",
           "faster": r"rapido|mejor(?:ar|o)|estilo", "corner": r"pierdo|perdiendo|perder|gano|ganando|curvas?|fren\w+|acelera\w*",
           "fuel": r"combustible|gasolina", "box": r"box|boxes|pits?|parar|parada|estrategia",
           "tyres": r"neumaticos?|ruedas?|gomas?|desgaste", "gap": r"distancia|diferencia|delante|detras",
           "damage": r"danos?|aleron|roto", "weather": r"clima", "wet": r"lluvia|llover|llueve|mojado",
           "position": r"posicion|puesto", "record": r"mejor vuelta|record", "rival": r"rival|pole", "laps": r"vueltas?", "last": r"ultima", "time": r"tiempo",
           "left": r"quedan?|faltan?", "change": r"cambia\w*|pon|ponme|quiero|dame|monta",
           "soft": r"bland[oa]s?|suaves?", "medium": r"medi[oa]s?", "hard": r"dur[oa]s?", "inter": r"intermedi[oa]s?",
           "start": r"salida", "radio": r"radio",
           "should": r"debo|deberia|cuando|cuales|que|cual|como|si|no|estan?"},
    "fr": {"setup": r"setup|reglages?", "understeer": r"sous ?vir\w*", "oversteer": r"sur ?vir\w*",
           "faster": r"vite|rapide|ameliorer|progresser|style", "corner": r"perds?|perdu|gagne\w*|virages?|frein\w*|accelera\w*",
           "fuel": r"carburant|essence", "box": r"box|stands?|arret\w*|strategie",
           "tyres": r"pneus?|gommes?|usure", "gap": r"ecarts?|devant|derriere", "damage": r"degats?|dommages?|aileron|casse",
           "weather": r"meteo", "wet": r"pluie|pleuvoir|pleut", "position": r"position|place", "record": r"meilleur\w*|record", "rival": r"rival|pole", "laps": r"tours?",
           "last": r"dernier", "time": r"temps", "left": r"reste\w*",
           "change": r"change\w*|mets|mettre|monte|veux|donne\w*|passe", "soft": r"tendres?", "medium": r"mediums?",
           "hard": r"dure?s?", "inter": r"inter\w*",
           "start": r"depart", "radio": r"radio",
           "should": r"dois|devrais|quand|quels?|quelles?|comment|pourquoi|si|pas|est|sont"},
    "it": {"setup": r"setup|assetto", "understeer": r"sottosterz\w*", "oversteer": r"sovrasterz\w*",
           "faster": r"veloc[ei]|migliorare|stile", "corner": r"perdo|perdendo|guadagn\w*|curv[ae]|fren\w+|accelera\w*",
           "fuel": r"carburante|benzina", "box": r"box|pit|sosta|fermar\w*|strategia",
           "tyres": r"gomm[ae]|pneumatic[oi]|usura", "gap": r"distacc\w*|davanti|dietro", "damage": r"dann[oi]|ala|rott[oa]",
           "weather": r"meteo", "wet": r"pioggia|piove\w*|bagnato", "position": r"posizione", "record": r"miglior\w*|record", "rival": r"rivale|pole", "laps": r"gir[oi]",
           "last": r"ultimo", "time": r"tempo", "left": r"mancano|restano|rimangono",
           "change": r"cambia\w*|mett[ie]\w*|monta\w*|voglio|passa", "soft": r"morbid\w+", "medium": r"medi[ae]",
           "hard": r"dur[ae]", "inter": r"intermedi[ae]?",
           "start": r"partenza", "radio": r"radio",
           "should": r"devo|dovrei|quando|quali|quale|come|perche|se|non|sono"},
    "pt": {"setup": r"setup|acerto|ajustes?|configuracao", "understeer": r"subester\w*", "oversteer": r"sobre ?ester\w*",
           "faster": r"rapido|melhorar|estilo", "corner": r"perco|perdendo|perder|ganh\w*|curvas?|fre[ia]\w*|acelera\w*",
           "fuel": r"combustivel|gasolina", "box": r"box|boxes|pit|parar|parada|estrategia", "tyres": r"pneus?|desgaste",
           "gap": r"distancia|diferenca|frente|atras", "damage": r"danos?|asa|quebr\w*", "weather": r"clima|previsao",
           "wet": r"chuva|chover|chovendo|molhado", "position": r"posicao", "record": r"melhor volta|recorde", "rival": r"rival|pole", "laps": r"voltas?", "last": r"ultima",
           "time": r"tempo", "left": r"faltam?|restam?|restantes", "change": r"troca\w*|muda\w*|coloca\w*|quero|poe",
           "soft": r"maci[oa]s?|leves?", "medium": r"medios?", "hard": r"duros?", "inter": r"intermediarios?",
           "start": r"largada", "radio": r"radio",
           "should": r"devo|deveria|quando|quais|qual|como|se|nao|estao"},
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
}


# What drivers ask. When the free text makes no sense, the one that sounds the most like it is used. See Ears.guess.
QUESTIONS = {
    "en": ("Weather.", "Weather update.", "What's the weather?", "Setup.", "Set up.", "My setup.", "Radio check.", "How was my start?",
           "Fuel.", "How's my fuel?", "Tyres.", "Tires.", "How are my tyres?", "How are my tires?", "Gaps.", "What's the gap?", "Who's behind me?",
           "Who's ahead?", "Pit stop.", "Should I box?", "Pit window.", "Box.", "Damage.", "Do I have damage?", "Corners.",
           "Where am I losing time?", "Laps left.", "How many laps left?", "Position.", "What position am I in?", "Last lap time.",
           "What's my best lap?", "Be quiet.", "Say that again.", "Repeat.", "Talk to me.", "Change tyres to soft.",
           "Change tyres to medium.", "Change tyres to hard."),
    "es": ("El clima.", "¿Cómo está el clima?", "¿Va a llover?", "Reglajes.", "Setup.", "Prueba de radio.", "¿Cómo fue mi salida?",
           "Combustible.", "¿Cómo voy de combustible?", "Neumáticos.", "¿Cómo están mis neumáticos?", "¿Cuál es la distancia?",
           "¿Quién va detrás?", "¿Quién va delante?", "¿Cuándo entro a boxes?", "Parada en boxes.", "Daños.", "¿Tengo daños?", "Curvas.",
           "¿Dónde pierdo tiempo?", "¿Cuántas vueltas quedan?", "Mi posición.", "Última vuelta.", "¿Cuál es mi mejor vuelta?", "Silencio.",
           "Repite.", "Háblame.", "Cambia a neumáticos blandos.", "Cambia a neumáticos medios.", "Cambia a neumáticos duros."),
    "fr": ("La météo.", "Quelle est la météo ?", "Est-ce qu'il va pleuvoir ?", "Réglages.", "Setup.", "Test radio.",
           "Comment était mon départ ?", "Carburant.", "Combien de carburant ?", "Les pneus.", "Comment sont mes pneus ?", "Quel est l'écart ?",
           "Qui est derrière ?", "Qui est devant ?", "Quand est-ce que je m'arrête ?", "Arrêt aux stands.", "Dégâts.",
           "Est-ce que j'ai des dégâts ?", "Les virages.", "Où est-ce que je perds du temps ?", "Combien de tours il reste ?", "Ma position.",
           "Mon dernier tour.", "Mon meilleur tour ?", "Silence.", "Répète.", "Parle-moi.", "Mets les pneus tendres.", "Mets les pneus médiums.",
           "Mets les pneus durs."),
    "it": ("Il meteo.", "Com'è il meteo?", "Pioverà?", "Assetto.", "Setup.", "Prova radio.", "Com'è andata la partenza?", "Carburante.",
           "Quanto carburante ho?", "Le gomme.", "Come sono le gomme?", "Qual è il distacco?", "Chi c'è dietro?", "Chi c'è davanti?",
           "Quando mi fermo ai box?", "Pit stop.", "Danni.", "Ho dei danni?", "Le curve.", "Dove perdo tempo?", "Quanti giri mancano?",
           "La mia posizione.", "Ultimo giro.", "Il mio miglior giro?", "Silenzio.", "Ripeti.", "Parlami.", "Metti le gomme morbide.",
           "Metti le gomme medie.", "Metti le gomme dure."),
    "pt": ("O clima.", "Como está o clima?", "Vai chover?", "Acerto.", "Setup.", "Teste de rádio.", "Como foi minha largada?", "Combustível.",
           "Quanto combustível eu tenho?", "Os pneus.", "Como estão meus pneus?", "Qual é a distância?", "Quem está atrás?",
           "Quem está na frente?", "Quando eu paro no box?", "Parada no box.", "Danos.", "Eu tenho danos?", "As curvas.",
           "Onde eu perco tempo?", "Quantas voltas faltam?", "Minha posição.", "Última volta.", "Qual é minha melhor volta?", "Silêncio.",
           "Repete.", "Fala comigo.", "Troca para pneus macios.", "Troca para pneus médios.", "Troca para pneus duros."),
}


def command(question, lang):
    """repeat, quiet, talk or chat, if that's all the driver said."""
    said = re.sub(r"^(?:ok(?:ay)?|hey|please) | (?:please|por favor|s il te plait|per favore|now)$", "", plain(question))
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
    return text if lang == "en" else re.sub(r"(\d)\.(\d)", r"\1,\2", text)

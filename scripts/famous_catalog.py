"""Curated dataset of 1,000 famous user profiles (4 x 250) and 120 famous band/artist managers.

Categories (250 each = 1,000 unique user profiles):
  - football:   Famous football / soccer players (men & women, legends & active stars)
  - science:    Historical scientists, mathematicians, inventors & computer pioneers
  - superhero:  Iconic superheroes & alter-egos (Marvel, DC & comics)
  - sports:     Multi-sport athletes (F1 incl. Checo Perez, NBA, Tennis, Boxing, Athletics,
                Swimming, Gymnastics, Golf, NFL, MLB, Cycling, MotoGP, UFC, etc.)

Additional catalog (120 unique band/artist managers across genres):
  - rock, indie, electronic, pop, latin, jazz, classical, acoustic, other
"""
from __future__ import annotations

import json
import random
import unicodedata
from pathlib import Path
from typing import Any

DOMAIN = "ticketguard.test"

FRENCH_CITIES = ("Pau", "Bordeaux", "Toulouse", "Paris", "Lyon", "Bayonne", "Marseille", "Nice")
MEXICAN_CITIES = ("Mexico City", "Monterrey", "Guadalajara", "Puebla", "Querétaro", "Mérida")
GLOBAL_CITIES = (*MEXICAN_CITIES, *FRENCH_CITIES, "Madrid", "Barcelona", "London", "Milan", "Buenos Aires", "Tokyo")

# ── 250 Famous Footballers ───────────────────────────────────────────────────

FOOTBALLERS: list[str] = [
    # Icons & Legends
    "Lionel Messi", "Cristiano Ronaldo", "Pelé Nascimento", "Diego Maradona", "Zinedine Zidane",
    "Ronaldinho Gaúcho", "Ronaldo Nazário", "Johan Cruyff", "Franz Beckenbauer", "Alfredo Di Stéfano",
    "Ferenc Puskás", "Michel Platini", "Eusébio da Silva", "Garrincha dos Santos", "Zico Coimbra",
    "Romário de Souza", "Rivaldo Ferreira", "Kaká Leite", "Roberto Carlos", "Cafu Evangelista",
    "Paolo Maldini", "Franco Baresi", "Roberto Baggio", "Andrea Pirlo", "Gianluigi Buffon",
    "Dino Zoff", "Francesco Totti", "Alessandro Del Piero", "Fabio Cannavaro", "Alessandro Nesta",
    "Gennaro Gattuso", "Filippo Inzaghi", "Christian Vieri", "Gianfranco Zola", "Marco Tardelli",
    "Thierry Henry", "Patrick Vieira", "Claude Makélélé", "Lilian Thuram", "Marcel Desailly",
    "Eric Cantona", "Jean-Pierre Papin", "Didier Deschamps", "Fabien Barthez", "Bixente Lizarazu",
    "Iker Casillas", "Xavi Hernández", "Andrés Iniesta", "Carles Puyol", "Sergio Ramos",
    "David Villa", "Fernando Torres", "Raúl González", "Sergio Busquets", "Xabi Alonso",
    "Gerard Piqué", "Cesc Fàbregas", "David Silva", "Jordi Alba", "Emilio Butragueño",
    "Gerd Müller", "Lothar Matthäus", "Karl-Heinz Rummenigge", "Oliver Kahn", "Philipp Lahm",
    "Bastian Schweinsteiger", "Miroslav Klose", "Manuel Neuer", "Toni Kroos", "Thomas Müller",
    "Mesut Özil", "Michael Ballack", "Jürgen Klinsmann", "Rudi Völler", "Andreas Brehme",
    "Bobby Charlton", "Bobby Moore", "Gary Lineker", "Alan Shearer", "David Beckham",
    "Wayne Rooney", "Steven Gerrard", "Frank Lampard", "Paul Scholes", "Rio Ferdinand",
    "John Terry", "Ashley Cole", "Michael Owen", "Paul Gascoigne", "George Best",
    "Ryan Giggs", "Gareth Bale", "Kenny Dalglish", "Denis Law", "Roy Keane",
    "Marco van Basten", "Ruud Gullit", "Frank Rijkaard", "Dennis Bergkamp", "Clarence Seedorf",
    "Edwin van der Sar", "Arjen Robben", "Wesley Sneijder", "Robin van Persie", "Edgar Davids",
    "Patrick Kluivert", "Ronald Koeman", "Ruud van Nistelrooy", "Johan Neeskens", "Virgil van Dijk",
    # Mexican & CONCACAF Icons
    "Hugo Sánchez", "Rafael Márquez", "Cuauhtémoc Blanco", "Jorge Campos", "Guillermo Ochoa",
    "Javier Hernández", "Andrés Guardado", "Hirving Lozano", "Raúl Jiménez", "Edson Álvarez",
    "Santiago Giménez", "Carlos Vela", "Giovani dos Santos", "Jared Borgetti", "Luis Hernández",
    "Claudio Suárez", "Alberto García Aspe", "Ramón Ramírez", "Oswaldo Sánchez", "Pavel Pardo",
    "Héctor Moreno", "Héctor Herrera", "Jesús Corona", "Oribe Peralta", "Carlos Salcido",
    "Keylor Navas", "Landon Donovan", "Clint Dempsey", "Christian Pulisic", "Alphonso Davies",
    # South American Stars
    "Gabriel Batistuta", "Hernán Crespo", "Juan Román Riquelme", "Javier Zanetti", "Ángel Di María",
    "Sergio Agüero", "Carlos Tevez", "Mario Kempes", "Daniel Passarella", "Javier Mascherano",
    "Emiliano Martínez", "Julián Álvarez", "Lautaro Martínez", "Enzo Fernández", "Alexis Mac Allister",
    "Rodrigo De Paul", "Cristian Romero", "Neymar da Silva", "Dani Alves", "Marcelo Vieira",
    "Thiago Silva", "Casemiro Casimiro", "Alisson Becker", "Ederson Moraes", "Vinícius Júnior",
    "Rodrygo Goes", "Raphinha Belloli", "Gabriel Jesus", "Socrates Brasileiro", "Sócrates Oliveira",
    "Luis Suárez", "Edinson Cavani", "Diego Forlán", "Diego Godín", "Federico Valverde",
    "Enzo Francescoli", "Carlos Valderrama", "Radamel Falcao", "James Rodríguez", "Luis Díaz",
    "Faustino Asprilla", "René Higuita", "Alexis Sánchez", "Arturo Vidal", "Iván Zamorano",
    "Marcelo Salas", "Claudio Bravo", "Teófilo Cubillas", "Paolo Guerrero", "Antonio Valencia",
    "Moisés Caicedo", "José Luis Chilavert", "Salomón Rondón", "Juan Arango", "Roque Santa Cruz",
    # Modern European & Global Stars
    "Kylian Mbappé", "Antoine Griezmann", "Karim Benzema", "N'Golo Kanté", "Paul Pogba",
    "Olivier Giroud", "Ousmane Dembélé", "Aurélien Tchouaméni", "Eduardo Camavinga", "William Saliba",
    "Erling Haaland", "Martin Ødegaard", "Kevin De Bruyne", "Eden Hazard", "Thibaut Courtois",
    "Romelu Lukaku", "Vincent Kompany", "Luka Modrić", "Ivan Rakitić", "Mario Mandžukić",
    "Davor Šuker", "Joško Gvardiol", "Robert Lewandowski", "Wojciech Szczęsny", "Zbigniew Boniek",
    "Zlatan Ibrahimović", "Henrik Larsson", "Alexander Isak", "Peter Schmeichel", "Michael Laudrup",
    "Christian Eriksen", "Harry Kane", "Jude Bellingham", "Phil Foden", "Bukayo Saka",
    "Declan Rice", "Cole Palmer", "Trent Alexander-Arnold", "Lamine Yamal", "Pedri González",
    "Gavi Páez", "Rodri Hernández", "Dani Carvajal", "Nico Williams", "Álvaro Morata",
    "Bruno Fernandes", "Bernardo Silva", "Rúben Dias", "Rafael Leão", "Luís Figo",
    "Pepe Ferreira", "Rui Costa", "Deco Souza", "Gianluigi Donnarumma", "Nicolò Barella",
    "Federico Chiesa", "Alessandro Bastoni", "Jamal Musiala", "Florian Wirtz", "Joshua Kimmich",
    "Ilkay Gündoğan", "Frenkie de Jong", "Cody Gakpo", "Jan Oblak", "Petr Čech",
    "Pavel Nedvěd", "Gheorghe Hagi", "Hristo Stoichkov", "Andriy Shevchenko", "Lev Yashin",
    "Khvicha Kvaratskhelia", "Son Heung-min", "Park Ji-sung", "Hidetoshi Nakata", "Kaoru Mitoma",
    "Takefusa Kubo", "Mohamed Salah", "Didier Drogba", "Samuel Eto'o", "George Weah",
    "Sadio Mané", "Yaya Touré", "Riyad Mahrez", "Achraf Hakimi", "Victor Osimhen",
    "Jay-Jay Okocha", "Michael Essien", "Roger Milla", "Pierre-Emerick Aubameyang", "Kalidou Koulibaly",
    # Women's Football Legends & Stars
    "Marta Vieira", "Alexia Putellas", "Aitana Bonmatí", "Megan Rapinoe", "Alex Morgan",
    "Mia Hamm", "Abby Wambach", "Carli Lloyd", "Trinity Rodman", "Sophia Smith",
    "Sam Kerr", "Ada Hegerberg", "Birgit Prinz", "Homare Sawa", "Christine Sinclair",
    "Lucy Bronze", "Lauren James", "Beth Mead", "Wendie Renard", "Eugénie Le Sommer",
    "Pernille Harder", "Vivianne Miedema", "Lieke Martens", "Jenni Hermoso", "Salma Paralluelo",
    "Charlyn Corral", "Maribel Domínguez", "Kenti Robles", "Katty Martínez", "Lizbeth Ovalle",
]

# ── 250 Historical Scientists & Pioneers ─────────────────────────────────────

SCIENTISTS: list[str] = [
    # Physics & Astronomy
    "Albert Einstein", "Isaac Newton", "Marie Curie", "Nikola Tesla", "Galileo Galilei",
    "Stephen Hawking", "Richard Feynman", "Carl Sagan", "Niels Bohr", "Max Planck",
    "Werner Heisenberg", "Erwin Schrödinger", "Paul Dirac", "Enrico Fermi", "Robert Oppenheimer",
    "Michael Faraday", "James Clerk Maxwell", "Johannes Kepler", "Nicolaus Copernicus", "Tycho Brahe",
    "Edwin Hubble", "Vera Rubin", "Jocelyn Bell Burnell", "Cecilia Payne-Gaposchkin", "Henrietta Swan Leavitt",
    "Annie Jump Cannon", "Subrahmanyan Chandrasekhar", "Satyendra Nath Bose", "Chandrasekhara Raman", "Lise Meitner",
    "Chien-Shiung Wu", "Maria Goeppert Mayer", "Donna Strickland", "Andrea Ghez", "Fabiola Gianotti",
    "Pierre Curie", "Henri Becquerel", "Wilhelm Röntgen", "Ernest Rutherford", "Joseph John Thomson",
    "Robert Millikan", "Arthur Compton", "Louis de Broglie", "Wolfgang Pauli", "Max Born",
    "Murray Gell-Mann", "Peter Higgs", "François Englert", "Kip Thorne", "Roger Penrose",
    "Freeman Dyson", "John Archibald Wheeler", "Abdus Salam", "Steven Weinberg", "Sheldon Glashow",
    "Hideki Yukawa", "Sin-Itiro Tomonaga", "Julian Schwinger", "Lev Landau", "Pyotr Kapitsa",
    "Andrei Sakharov", "Hendrik Lorentz", "Pieter Zeeman", "Christian Huygens", "Heinrich Hertz",
    "Georg Ohm", "Alessandro Volta", "André-Marie Ampère", "Charles-Augustin de Coulomb", "Hans Christian Ørsted",
    "James Prescott Joule", "Lord Kelvin", "Ludwig Boltzmann", "Sadi Carnot", "Rudolf Clausius",
    "Daniel Bernoulli", "Blaise Pascal", "Evangelista Torricelli", "Robert Hooke", "Thomas Young",
    "Augustin-Jean Fresnel", "Christian Doppler", "Léon Foucault", "Albert Michelson", "Edward Morley",
    "William Herschel", "Caroline Herschel", "Edmond Halley", "Giovanni Cassini", "Christiaan Huygens",
    "Georges Lemaître", "Fred Hoyle", "Frank Drake", "Jill Tarter", "Neil deGrasse Tyson",
    "Michio Kaku", "Brian Cox", "Julieta Fierro", "Guillermo Haro", "Manuel Sandoval Vallarta",
    # Chemistry & Materials
    "Antoine Lavoisier", "Marie-Anne Lavoisier", "Dmitri Mendeleev", "Rosalind Franklin", "Linus Pauling",
    "Robert Boyle", "John Dalton", "Amedeo Avogadro", "Joseph Louis Gay-Lussac", "Humphry Davy",
    "Jöns Jacob Berzelius", "Friedrich Wöhler", "August Kekulé", "Alfred Nobel", "Fritz Haber",
    "Carl Bosch", "Svante Arrhenius", "Jacobus van 't Hoff", "Wilhelm Ostwald", "Gilbert Lewis",
    "Dorothy Hodgkin", "Irène Joliot-Curie", "Ada Yonath", "Frances Arnold", "Carolyn Bertozzi",
    "Emmanuelle Charpentier", "Jennifer Doudna", "Mario Molina", "Luis Ernesto Miramontes", "Andrés Manuel del Río",
    "Ahmed Zewail", "Otto Hahn", "Glenn Seaborg", "Henry Cavendish", "Joseph Priestley",
    "Carl Wilhelm Scheele", "Stanislao Cannizzaro", "Emil Fischer", "Robert Woodward", "Roald Hoffmann",
    "George Washington Carver", "Percy Lavon Julian", "Stephanie Kwolek", "Alice Ball", "Gerty Cori",
    "Carl Cori", "Gertrude Elion", "George Hitchings", "Akira Yoshino", "John Goodenough",
    # Biology, Medicine & Natural Science
    "Charles Darwin", "Gregor Mendel", "Louis Pasteur", "Alexander Fleming", "Edward Jenner",
    "Robert Koch", "Joseph Lister", "Florence Nightingale", "Elizabeth Blackwell", "Ignaz Semmelweis",
    "William Harvey", "Andreas Vesalius", "Antonie van Leeuwenhoek", "Carl Linnaeus", "Alexander von Humboldt",
    "Alfred Russel Wallace", "Thomas Henry Huxley", "Francis Crick", "James Watson", "Maurice Wilkins",
    "Barbara McClintock", "Rita Levi-Montalcini", "Tu Youyou", "Katalin Karikó", "Drew Weissman",
    "Santiago Ramón y Cajal", "Severo Ochoa", "Camillo Golgi", "Ivan Pavlov", "Sigmund Freud",
    "Jane Goodall", "Dian Fossey", "Birutė Galdikas", "Rachel Carson", "Lynn Margulis",
    "Stephen Jay Gould", "Richard Dawkins", "Edward Osborne Wilson", "Craig Venter", "Frederick Sanger",
    "Kary Mullis", "Jonas Salk", "Albert Sabin", "Paul Ehrlich", "Emil von Behring",
    "Karl Landsteiner", "Frederick Banting", "Charles Best", "Elizabeth Blackburn", "Carol Greider",
    "Shinya Yamanaka", "John Gurdon", "Sydney Brenner", "Christiane Nüsslein-Volhard", "May-Britt Moser",
    "Edvard Moser", "Evangelina Villegas", "Helia Bravo Hollis", "Maximino Martínez", "Arturo Rosenblueth",
    # Mathematics & Computing
    "Alan Turing", "Ada Lovelace", "Katherine Johnson", "Grace Hopper", "Margaret Hamilton",
    "Carl Friedrich Gauss", "Leonhard Euler", "Euclid of Alexandria", "Archimedes of Syracuse", "Pythagoras of Samos",
    "Hypatia of Alexandria", "Muhammad al-Khwarizmi", "Omar Khayyam", "Leonardo Fibonacci", "René Descartes",
    "Pierre de Fermat", "Gottfried Wilhelm Leibniz", "Joseph-Louis Lagrange", "Pierre-Simon Laplace", "Joseph Fourier",
    "Augustin-Louis Cauchy", "Évariste Galois", "Niels Henrik Abel", "Bernhard Riemann", "Georg Cantor",
    "Henri Poincaré", "David Hilbert", "Emmy Noether", "Sophie Germain", "Sofia Kovalevskaya",
    "Maryam Mirzakhani", "Kurt Gödel", "John von Neumann", "Srinivasa Ramanujan", "Godfrey Hardy",
    "Paul Erdős", "John Nash", "Benoit Mandelbrot", "Andrew Wiles", "Terence Tao",
    "Grigori Perelman", "Claude Shannon", "Alonzo Church", "Charles Babbage", "George Boole",
    "Konrad Zuse", "John Backus", "Edsger Dijkstra", "Donald Knuth", "Dennis Ritchie",
    "Ken Thompson", "Brian Kernighan", "Bjarne Stroustrup", "Guido van Rossum", "Linus Torvalds",
    "Tim Berners-Lee", "Vint Cerf", "Bob Kahn", "Radia Perlman", "Barbara Liskov",
    "Frances Allen", "Shafi Goldwasser", "Leslie Lamport", "Geoffrey Hinton", "Yann LeCun",
    "Yoshua Bengio", "Fei-Fei Li", "Whitfield Diffie", "Martin Hellman", "Ron Rivest",
    # Inventors & Classical Polymaths
    "Leonardo da Vinci", "Ibn Sina Avicenna", "Ibn al-Haytham", "Al-Biruni", "Zhang Heng",
    "Shen Kuo", "Johannes Gutenberg", "James Watt", "Thomas Edison", "Alexander Graham Bell",
    "Guglielmo Marconi", "Hedy Lamarr", "Guillermo González Camarena", "Wright Orville", "Wright Wilbur",
    "Robert Goddard", "Wernher von Braun", "Sergei Korolev", "Yuri Gagarin", "Neil Armstrong",
    "Valentina Tereshkova", "Sally Ride", "Mae Jemison", "Rodolfo Neri Vela", "José Hernández Moreno",
]

# ── 250 Iconic Superheroes & Alter-Egos ──────────────────────────────────────

SUPERHEROES: list[str] = [
    # Marvel Core & Avengers
    "Peter Parker", "Tony Stark", "Steve Rogers", "Natasha Romanoff", "Bruce Banner",
    "Thor Odinson", "Clint Barton", "Wanda Maximoff", "Pietro Maximoff", "T'Challa Udaku",
    "Shuri Udaku", "Stephen Strange", "Carol Danvers", "Sam Wilson", "Bucky Barnes",
    "Scott Lang", "Hope van Dyne", "Hank Pym", "Janet van Dyne", "James Rhodes",
    "Vision Synthezoid", "Nick Fury", "Maria Hill", "Peggy Carter", "Sharon Carter",
    "Shang-Chi Zheng", "Kate Bishop", "Yelena Belova", "Kamala Khan", "Monica Rambeau",
    "America Chavez", "Riri Williams", "Cassie Lang", "Jennifer Walters", "Marc Spector",
    "Simon Williams", "Dane Whitman", "Sersi Eternal", "Ikaris Eternal", "Thena Eternal",
    "Makkari Eternal", "Phastos Eternal", "Kingo Eternal", "Gilgamesh Eternal", "Ajak Eternal",
    "Valkyrie Brunnhilde", "Jane Foster", "Heimdall Asgard", "Lady Sif", "Beta Ray Bill",
    # Spider-Verse & Street-Level Marvel
    "Miles Morales", "Gwen Stacy", "Miguel O'Hara", "Ben Reilly", "Kaine Parker",
    "Cindy Moon", "Jessica Drew", "Anya Corazon", "Hobie Brown", "Pavitr Prabhakar",
    "Peni Parker", "Peter Porker", "Mayday Parker", "Matt Murdock", "Elektra Natchios",
    "Jessica Jones", "Luke Cage", "Danny Rand", "Colleen Wing", "Misty Knight",
    "Frank Castle", "Eric Brooks", "Johnny Blaze", "Robbie Reyes", "Danny Ketch",
    "Wade Wilson", "Domino Thurman", "Nathan Summers", "Cloak Tyrone", "Dagger Tandy",
    # X-Men & Mutants
    "Logan Howlett", "Charles Xavier", "Ororo Munroe", "Scott Summers", "Jean Grey",
    "Hank McCoy", "Kurt Wagner", "Bobby Drake", "Warren Worthington", "Anna Marie Rogue",
    "Remy LeBeau", "Kitty Pryde", "Piotr Rasputin", "Jubilee Lee", "Laura Kinney",
    "Emma Frost", "Betsy Braddock", "Kwannon Psylocke", "Illyana Rasputin", "Alex Summers",
    "Lorna Dane", "Lucas Bishop", "Alison Blaire", "Rahne Sinclair", "Danielle Moonstar",
    "Roberto da Costa", "Sam Guthrie", "Tabitha Smith", "Sean Cassidy", "Theresa Cassidy",
    "Shiro Yoshida", "James Proudstar", "John Proudstar", "Forge Cheyenne", "Jubil Lee",
    "Rachel Summers", "Hope Summers", "Nate Grey", "Madrox Jamie", "Monet St. Croix",
    "Jubilation Chen", "Caleb Daken", "Gabby Kinney", "Armor Hisako", "Quentin Quire",
    # Fantastic Four & Cosmic Marvel
    "Reed Richards", "Susan Storm", "Johnny Storm", "Ben Grimm", "Franklin Richards",
    "Valeria Richards", "Norrin Radd", "Peter Quill", "Gamora Zen", "Drax Douglas",
    "Rocket Raccoon", "Groot Flora", "Mantis Brandt", "Nebula Luphomoid", "Adam Warlock",
    "Richard Rider", "Sam Alexander", "Phyla-Vell Kree", "Wendell Vaughn", "Mar-Vell Kree",
    "Blackagar Boltagon", "Medusalith Amaquelin", "Crystalia Amaquelin", "Gorgon Petragon", "Karnak Mander",
    "Namor McKenzie", "Brian Braddock", "Elsa Bloodstone", "Clea Strange", "Wong Kamar",
    # DC Justice League & Bat-Family
    "Bruce Wayne", "Clark Kent", "Diana Prince", "Barry Allen", "Hal Jordan",
    "Arthur Curry", "Victor Stone", "J'onn J'onzz", "Oliver Queen", "Dinah Lance",
    "Dick Grayson", "Barbara Gordon", "Tim Drake", "Jason Todd", "Damian Wayne",
    "Cassandra Cain", "Stephanie Brown", "Kate Kane", "Luke Fox", "Duke Thomas",
    "Helena Bertinelli", "Selina Kyle", "Terry McGinnis", "Jean-Paul Valley", "Alfred Pennyworth",
    # Superman, Flash, Lanterns & Aquaman Families
    "Kara Zor-El", "Conner Kent", "Jon Kent", "John Henry Irons", "Natasha Irons",
    "Karen Starr", "Wally West", "Bart Allen", "Jay Garrick", "Jesse Chambers",
    "Max Mercury", "Avery Ho", "John Stewart", "Kyle Rayner", "Guy Gardner",
    "Jessica Cruz", "Simon Baz", "Alan Scott", "Jo Mullein", "Kilowog Bolovax",
    "Mera Xebel", "Garth Tempest", "Jackson Hyde", "Tula Aquagirl", "Donna Troy",
    "Cassie Sandsmark", "Yara Flor", "Nubia Themyscira", "Artemis Bana", "Hippolyta Queen",
    # Titans, Justice Society, Magic & Street DC
    "Koriand'r Starfire", "Rachel Roth", "Garfield Logan", "Roy Harper", "Jaime Reyes",
    "Ted Kord", "Dan Garrett", "Michael Jon Carter", "Ray Palmer", "Ryan Choi",
    "Ronnie Raymond", "Jefferson Pierce", "Virgil Hawkins", "Billy Batson", "Mary Bromfield",
    "Freddy Freeman", "Zatanna Zatara", "John Constantine", "Kent Nelson", "Khalid Nassour",
    "Alec Holland", "Boston Brand", "Jason Blood", "Carter Hall", "Shayera Hol",
    "Kendra Saunders", "Courtney Whitmore", "Rex Tyler", "Rick Tyler", "Wesley Dodds",
    "Pieter Cross", "Charles McNider", "Al Pratt", "Ted Grant", "Michael Holt",
    "Patrick O'Brian", "Ralph Dibny", "Renee Montoya", "Vic Sage", "Mari McCabe",
    "Tatsu Yamashiro", "Zinda Blake", "Scott Free", "Big Barda", "Orion New Genesis",
    # Independent, Anime & Classic Heroes
    "Mark Grayson", "Samantha Eve Wilkins", "Rex Sloan", "Al Simmons", "Hellboy Anung",
    "Abe Sapien", "Liz Sherman", "Leonardo Hamato", "Raphael Hamato", "Donatello Hamato",
    "Michelangelo Hamato", "Izuku Midoriya", "Toshinori Yagi", "Katsuki Bakugo", "Shoto Todoroki",
    "Ochaco Uraraka", "Saitama OnePunch", "Genos Cyborg", "Son Goku", "Son Gohan",
    "Usagi Tsukino", "Monkey D. Luffy", "Naruto Uzumaki", "Ben Tennyson", "Danny Fenton",
    "Kim Possible", "Elastigirl Helen Parr", "Bob Parr", "Violet Parr", "Dash Parr",
    "Frozone Lucius Best", "Zorro Diego de la Vega", "Kalimán Hombre Increíble", "El Santo Guzmán", "Blue Demon Muñoz",
    "Chapulín Colorado", "Buffy Summers", "Korra Avatar", "Aang Avatar", "Optimus Prime",
]

# ── 250 Multi-Sport Athletes (F1, NBA, Tennis, Boxing, Athletics, etc.) ──────

ATHLETES: list[str] = [
    # Formula 1 & Motorsport (incl. Checo Pérez!)
    "Sergio Checo Pérez", "Max Verstappen", "Lewis Hamilton", "Ayrton Senna", "Michael Schumacher",
    "Fernando Alonso", "Charles Leclerc", "Lando Norris", "Carlos Sainz", "Oscar Piastri",
    "George Russell", "Sebastian Vettel", "Kimi Räikkönen", "Niki Lauda", "Alain Prost",
    "Juan Manuel Fangio", "Jim Clark", "Jackie Stewart", "Mika Häkkinen", "Damon Hill",
    "Jenson Button", "Nico Rosberg", "Daniel Ricciardo", "Valtteri Bottas", "Pierre Gasly",
    "Esteban Ocon", "Yuki Tsunoda", "Alex Albon", "Patricio O'Ward", "Pedro Rodríguez",
    "Ricardo Rodríguez", "Adrián Fernández", "Valentino Rossi", "Marc Márquez", "Jorge Lorenzo",
    "Sébastien Loeb", "Carlos Sainz Sr", "Ken Block", "Dale Earnhardt", "Danica Patrick",
    # Basketball (NBA & WNBA)
    "Michael Jordan", "Kobe Bryant", "LeBron James", "Stephen Curry", "Magic Johnson",
    "Larry Bird", "Kareem Abdul-Jabbar", "Wilt Chamberlain", "Bill Russell", "Shaquille O'Neal",
    "Tim Duncan", "Hakeem Olajuwon", "Dirk Nowitzki", "Kevin Durant", "Giannis Antetokounmpo",
    "Nikola Jokić", "Luka Dončić", "Victor Wembanyama", "Kawhi Leonard", "James Harden",
    "Russell Westbrook", "Chris Paul", "Dwyane Wade", "Allen Iverson", "Charles Barkley",
    "Scottie Pippen", "Dennis Rodman", "Kevin Garnett", "Steve Nash", "Tony Parker",
    "Manu Ginóbili", "Pau Gasol", "Marc Gasol", "Yao Ming", "Jayson Tatum",
    "Anthony Edwards", "Shai Gilgeous-Alexander", "Devin Booker", "Jimmy Butler", "Damian Lillard",
    "Eduardo Nájera", "Gustavo Ayón", "Juan Toscano-Anderson", "Jaime Jaquez Jr", "Diana Taurasi",
    "Sue Bird", "Candace Parker", "A'ja Wilson", "Breanna Stewart", "Caitlin Clark",
    # Tennis
    "Rafael Nadal", "Roger Federer", "Novak Djokovic", "Carlos Alcaraz", "Jannik Sinner",
    "Andy Murray", "Pete Sampras", "Andre Agassi", "Björn Borg", "John McEnroe",
    "Jimmy Connors", "Ivan Lendl", "Boris Becker", "Stefan Edberg", "Gustavo Kuerten",
    "Juan Martín del Potro", "Stan Wawrinka", "Daniil Medvedev", "Alexander Zverev", "Stefanos Tsitsipas",
    "Serena Williams", "Venus Williams", "Steffi Graf", "Martina Navratilova", "Chris Evert",
    "Billie Jean King", "Monica Seles", "Martina Hingis", "Maria Sharapova", "Justine Henin",
    "Iga Świątek", "Aryna Sabalenka", "Coco Gauff", "Naomi Osaka", "Ashleigh Barty",
    "Simona Halep", "Garbiñe Muguruza", "Gabriela Sabatini", "Raúl Ramírez", "Renata Zarazúa",
    # Boxing & Combat Sports
    "Saúl Canelo Álvarez", "Julio César Chávez", "Muhammad Ali", "Mike Tyson", "Manny Pacquiao",
    "Floyd Mayweather", "Sugar Ray Robinson", "Sugar Ray Leonard", "George Foreman", "Joe Frazier",
    "Rocky Marciano", "Joe Louis", "Jack Dempsey", "Roberto Durán", "Marvin Hagler",
    "Thomas Hearns", "Oscar De La Hoya", "Juan Manuel Márquez", "Marco Antonio Barrera", "Érik Morales",
    "Salvador Sánchez", "Ricardo Finito López", "Rubén Olivares", "Carlos Zárate", "Gennady Golovkin",
    "Oleksandr Usyk", "Tyson Fury", "Anthony Joshua", "Naoya Inoue", "Terence Crawford",
    "Vasiliy Lomachenko", "Katie Taylor", "Claressa Shields", "Jackie Nava", "Mariana Juárez",
    "Conor McGregor", "Khabib Nurmagomedov", "Anderson Silva", "Georges St-Pierre", "Jon Jones",
    "Amanda Nunes", "Ronda Rousey", "Brandon Moreno", "Alexa Grasso", "Yair Rodríguez",
    # Athletics, Swimming, Gymnastics & Olympic Sports
    "Usain Bolt", "Carl Lewis", "Jesse Owens", "Michael Johnson", "Haile Gebrselassie",
    "Eliud Kipchoge", "Mo Farah", "Armand Duplantis", "Noah Lyles", "Yohan Blake",
    "Florence Griffith-Joyner", "Jackie Joyner-Kersee", "Allyson Felix", "Shelly-Ann Fraser-Pryce", "Elaine Thompson-Herah",
    "Sydney McLaughlin", "Yulimar Rojas", "Caterine Ibargüen", "Ana Gabriela Guevara", "Alegna González",
    "Ernesto Canto", "Raúl González Rodríguez", "Daniel Bautista", "Michael Phelps", "Katie Ledecky",
    "Léon Marchand", "Ian Thorpe", "Mark Spitz", "Ryan Lochte", "Caeleb Dressel",
    "Sarah Sjöström", "Ariarne Titmus", "Simone Biles", "Nadia Comăneci", "Larisa Latynina",
    "Kohei Uchimura", "Suni Lee", "Rebeca Andrade", "Alexa Moreno", "Paola Espinosa",
    "Rommel Pacheco", "Osmar Olvera", "Fernando Platas", "Joaquín Capilla", "María del Rosario Espinoza",
    "Soraya Jiménez", "Alejandra Valencia", "Aída Román", "Nuria Diosdado", "Teddy Riner",
    # American Football, Baseball, Golf, Cycling & More
    "Tom Brady", "Patrick Mahomes", "Peyton Manning", "Joe Montana", "Jerry Rice",
    "Lawrence Taylor", "Barry Sanders", "Aaron Rodgers", "Lamar Jackson", "Travis Kelce",
    "Shohei Ohtani", "Babe Ruth", "Jackie Robinson", "Willie Mays", "Hank Aaron",
    "Derek Jeter", "Ken Griffey Jr", "Mariano Rivera", "Pedro Martínez", "Roberto Clemente",
    "Fernando Valenzuela", "Vinicio Castilla", "Randy Arozarena", "Julio Urías", "Aaron Judge",
    "Tiger Woods", "Jack Nicklaus", "Arnold Palmer", "Rory McIlroy", "Scottie Scheffler",
    "Jon Rahm", "Annika Sörenstam", "Lorena Ochoa", "Abraham Ancer", "Carlos Ortiz",
    "Tadej Pogačar", "Jonas Vingegaard", "Eddy Merckx", "Miguel Induráin", "Chris Froome",
    "Egan Bernal", "Nairo Quintana", "Richard Carapaz", "Isaac del Toro", "Marianne Vos",
    "Wayne Gretzky", "Sidney Crosby", "Connor McDavid", "Alexander Ovechkin", "Tony Hawk",
]

# ── 120 Famous Bands & Artists (Additional Database: Event Managers/Providers) ─

ARTISTS: list[tuple[str, str, str]] = [
    # (name, genre, home_city)
    # Rock (20)
    ("Queen", "rock", "London"),
    ("Pink Floyd", "rock", "London"),
    ("The Beatles", "rock", "London"),
    ("The Rolling Stones", "rock", "London"),
    ("Led Zeppelin", "rock", "London"),
    ("Nirvana", "rock", "Mexico City"),
    ("Foo Fighters", "rock", "Monterrey"),
    ("Red Hot Chili Peppers", "rock", "Mexico City"),
    ("Metallica", "rock", "Monterrey"),
    ("AC/DC", "rock", "Guadalajara"),
    ("Guns N' Roses", "rock", "Mexico City"),
    ("U2", "rock", "Dublin"),
    ("Green Day", "rock", "Monterrey"),
    ("Linkin Park", "rock", "Mexico City"),
    ("Muse", "rock", "London"),
    ("Pearl Jam", "rock", "Guadalajara"),
    ("Radiohead", "rock", "London"),
    ("Oasis", "rock", "London"),
    ("Blur", "rock", "London"),
    ("The Killers", "rock", "Monterrey"),
    # Indie (15)
    ("Arctic Monkeys", "indie", "London"),
    ("Tame Impala", "indie", "Mexico City"),
    ("The Strokes", "indie", "Mexico City"),
    ("Vampire Weekend", "indie", "Paris"),
    ("Arcade Fire", "indie", "Paris"),
    ("Florence + The Machine", "indie", "London"),
    ("Phoebe Bridgers", "indie", "Guadalajara"),
    ("Mitski", "indie", "Mexico City"),
    ("Mac DeMarco", "indie", "Monterrey"),
    ("MGMT", "indie", "Paris"),
    ("Interpol", "indie", "Mexico City"),
    ("Franz Ferdinand", "indie", "Bordeaux"),
    ("Phoenix", "indie", "Paris"),
    ("Two Door Cinema Club", "indie", "Toulouse"),
    ("Cigarettes After Sex", "indie", "Mexico City"),
    # Electronic (15)
    ("Daft Punk", "electronic", "Paris"),
    ("Disclosure", "electronic", "London"),
    ("Calvin Harris", "electronic", "London"),
    ("Tiësto", "electronic", "Monterrey"),
    ("Armin van Buuren", "electronic", "Mexico City"),
    ("Deadmau5", "electronic", "Guadalajara"),
    ("Skrillex", "electronic", "Mexico City"),
    ("Martin Garrix", "electronic", "Monterrey"),
    ("Fred again..", "electronic", "London"),
    ("Peggy Gou", "electronic", "Paris"),
    ("Rüfüs Du Sol", "electronic", "Mexico City"),
    ("Flume", "electronic", "Guadalajara"),
    ("ODESZA", "electronic", "Monterrey"),
    ("Justice", "electronic", "Paris"),
    ("The Chemical Brothers", "electronic", "London"),
    # Pop (15)
    ("Taylor Swift", "pop", "Mexico City"),
    ("Dua Lipa", "pop", "London"),
    ("The Weeknd", "pop", "Mexico City"),
    ("Billie Eilish", "pop", "Guadalajara"),
    ("Bruno Mars", "pop", "Mexico City"),
    ("Adele", "pop", "London"),
    ("Harry Styles", "pop", "Monterrey"),
    ("Olivia Rodrigo", "pop", "Mexico City"),
    ("Lady Gaga", "pop", "Paris"),
    ("Beyoncé", "pop", "Paris"),
    ("Rihanna", "pop", "London"),
    ("Coldplay", "pop", "Monterrey"),
    ("Ed Sheeran", "pop", "London"),
    ("Ariana Grande", "pop", "Mexico City"),
    ("Sabrina Carpenter", "pop", "Guadalajara"),
    # Latin (15)
    ("Café Tacvba", "latin", "Mexico City"),
    ("Zoé", "latin", "Mexico City"),
    ("Soda Stereo", "latin", "Buenos Aires"),
    ("Caifanes", "latin", "Mexico City"),
    ("Maná", "latin", "Guadalajara"),
    ("Enanitos Verdes", "latin", "Monterrey"),
    ("Los Fabulosos Cadillacs", "latin", "Buenos Aires"),
    ("Bad Bunny", "latin", "Mexico City"),
    ("Rosalía", "latin", "Barcelona"),
    ("Shakira", "latin", "Mexico City"),
    ("Peso Pluma", "latin", "Guadalajara"),
    ("Natalia Lafourcade", "latin", "Mexico City"),
    ("Julieta Venegas", "latin", "Monterrey"),
    ("Mon Laferte", "latin", "Mexico City"),
    ("Luis Miguel", "latin", "Mexico City"),
    # Jazz (10)
    ("Miles Davis", "jazz", "Paris"),
    ("John Coltrane", "jazz", "Paris"),
    ("Nina Simone", "jazz", "Pau"),
    ("Ella Fitzgerald", "jazz", "Paris"),
    ("Louis Armstrong", "jazz", "Bordeaux"),
    ("Chet Baker", "jazz", "Paris"),
    ("Bill Evans", "jazz", "Toulouse"),
    ("Herbie Hancock", "jazz", "Paris"),
    ("Kamasi Washington", "jazz", "London"),
    ("Snarky Puppy", "jazz", "Mexico City"),
    # Classical (10)
    ("Ludwig van Beethoven", "classical", "Paris"),
    ("Wolfgang Amadeus Mozart", "classical", "Paris"),
    ("Johann Sebastian Bach", "classical", "Lyon"),
    ("Frédéric Chopin", "classical", "Paris"),
    ("Pyotr Tchaikovsky", "classical", "London"),
    ("Antonio Vivaldi", "classical", "Milan"),
    ("Claude Debussy", "classical", "Paris"),
    ("Hans Zimmer", "classical", "London"),
    ("Ennio Morricone", "classical", "Milan"),
    ("Ludovico Einaudi", "classical", "Milan"),
    # Acoustic (10)
    ("John Mayer", "acoustic", "Mexico City"),
    ("Jack Johnson", "acoustic", "Guadalajara"),
    ("Bon Iver", "acoustic", "Paris"),
    ("José González", "acoustic", "Bordeaux"),
    ("Ben Howard", "acoustic", "London"),
    ("Ed Maverick", "acoustic", "Monterrey"),
    ("Kevin Kaarl", "acoustic", "Guadalajara"),
    ("Damien Rice", "acoustic", "Pau"),
    ("Iron & Wine", "acoustic", "Toulouse"),
    ("Fleet Foxes", "acoustic", "Paris"),
    # Other — Hip-Hop / R&B / Reggae / Alternative (10)
    ("Kendrick Lamar", "other", "Mexico City"),
    ("Tyler The Creator", "other", "Monterrey"),
    ("Frank Ocean", "other", "Paris"),
    ("SZA", "other", "London"),
    ("Bob Marley", "other", "Mexico City"),
    ("Gorillaz", "other", "London"),
    ("Anderson .Paak", "other", "Guadalajara"),
    ("Outkast", "other", "Monterrey"),
    ("Wu-Tang Clan", "other", "Paris"),
    ("Residente", "other", "Mexico City"),
]


_TRANSLIT = str.maketrans({
    "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "ß": "ss",
    "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "đ": "d", "Đ": "D",
})


def _slug(name: str) -> str:
    translit = name.translate(_TRANSLIT)
    plain = "".join(ch for ch in unicodedata.normalize("NFKD", translit) if not unicodedata.combining(ch))
    parts = ["".join(c for c in tok.lower() if c.isascii() and c.isalnum()) for tok in plain.replace("-", " ").split()]
    parts = [p for p in parts if p]
    return ".".join(parts)


def _unique_list(items: list[str], target: int, label: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for name in items:
        key = _slug(name)
        if key not in seen:
            seen.add(key)
            out.append(name)
    if len(out) < target:
        raise ValueError(f"{label} only has {len(out)} unique entries, need {target}")
    return out[:target]


def build_datasets(seed: int = 2026) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(seed)
    used_emails: set[str] = set()

    def make_email(name: str, suffix: str = "") -> str:
        base = _slug(name) + (f".{suffix}" if suffix else "")
        addr = f"{base}@{DOMAIN}"
        n = 2
        while addr in used_emails:
            addr = f"{base}.{n}@{DOMAIN}"
            n += 1
        used_emails.add(addr)
        return addr

    def make_phone(city: str) -> str:
        prefix = "+33 6" if city in FRENCH_CITIES else "+52 55"
        return f"{prefix} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)} {rng.randint(10, 99)}"

    # Special short alias for Checo Pérez so it's super easy to remember & type
    special_emails = {
        "Sergio Checo Pérez": f"checo.perez@{DOMAIN}",
        "Saúl Canelo Álvarez": f"canelo.alvarez@{DOMAIN}",
    }

    categories = [
        ("football", _unique_list(FOOTBALLERS, 250, "FOOTBALLERS")),
        ("science", _unique_list(SCIENTISTS, 250, "SCIENTISTS")),
        ("superhero", _unique_list(SUPERHEROES, 250, "SUPERHEROES")),
        ("sports", _unique_list(ATHLETES, 250, "ATHLETES")),
    ]

    users: list[dict[str, Any]] = []
    for category, names in categories:
        for name in names:
            city = rng.choice(GLOBAL_CITIES)
            if name in special_emails and special_emails[name] not in used_emails:
                addr = special_emails[name]
                used_emails.add(addr)
            else:
                addr = make_email(name)
            users.append({
                "name": name,
                "email": addr,
                "role": "user",
                "category": category,
                "city": city,
                "phone": make_phone(city),
            })

    artists: list[dict[str, Any]] = []
    for name, genre, city in ARTISTS:
        addr = make_email(name)
        artists.append({
            "name": name,
            "email": addr,
            "role": "manager",
            "genre": genre,
            "city": city,
            "phone": make_phone(city),
        })

    assert len(users) == 1000, f"Expected 1000 users, got {len(users)}"
    assert len({u["email"] for u in users}) == 1000
    assert len(artists) == 120, f"Expected 120 artists, got {len(artists)}"
    return users, artists


def export_json(out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    users, artists = build_datasets()
    users_path = out_dir / "dummy_users_1000.json"
    artists_path = out_dir / "artist_managers.json"
    users_path.write_text(json.dumps(users, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    artists_path.write_text(json.dumps(artists, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return users_path, artists_path


if __name__ == "__main__":
    data_dir = Path(__file__).resolve().parent / "data"
    up, ap = export_json(data_dir)
    print(f"Exported 1000 users -> {up}")
    print(f"Exported 120 artist managers -> {ap}")

<img src="custom_components/tauron_amiplus/brand/icon.png" width="72" height="72" alt="">

# Tauron AMIplus dla Home Assistant

Sprawdź, ile energii dom pobrał z sieci, ile do niej oddał i jaki był bilans. Integracja czyta dane z portalu TAURON eLicznik, pokazuje je w polskich encjach i uzupełnia godzinowe statystyki w panelu Energia. Odczyty pojawiają się w rytmie publikacji raportów przez operatora.

To niezależny fork integracji **Piotra Machowskiego**, oparty na wersji **v2.7.3**. Wersja 3 przenosi pobieranie danych poza start Home Assistant i zachowuje identyfikatory używane przez poprzednią integrację. [Projekt źródłowy](https://github.com/PiotrMachowski/Home-Assistant-custom-components-Tauron-AMIplus) · [Wydania i pliki do pobrania](https://github.com/dominik810/ha-tauron-amiplus/releases)

## Co zobaczysz w Home Assistant

| Dane | Jak je odczytać |
| --- | --- |
| Stan licznika poboru i oddania | Narastające wskazania licznika w kWh. Przy fotowoltaice oddanie oznacza energię wysłaną do sieci. |
| Pobór, oddanie i bilans | Podsumowania dobowe, miesięczne, roczne, za ostatnie 12 miesięcy oraz od wybranej daty. Dodatni bilans oznacza przewagę poboru, ujemny przewagę oddania. |
| Panel Energia | Godzinowe serie poboru i oddania oraz opcjonalne serie po zbilansowaniu. Dane strefowe zależą od raportów licznika. |
| Diagnostyka licznika | Taryfa, data profilu dobowego i liczba opublikowanych godzin poboru pozwalają sprawdzić, z jakiego dnia pochodzą odczyty. |

Zakres danych wybierzesz w opcjach integracji. Nazwy encji i formularze są dostępne po polsku i angielsku. Nazwy nadane ręcznie w Home Assistant mają pierwszeństwo.

## Jak działa wersja 3

- **Start HA.** Encje rejestrują się od razu. Pierwsze zapytanie do eLicznika rusza po uruchomieniu Home Assistant. Do uzyskania odpowiedzi encje mogą pokazywać stan „Niedostępny”.
- **Odświeżanie.** Integracja standardowo sprawdza portal co cztery godziny. W ramach jednego cyklu ponownie wykorzystuje pobrane raporty. Przy przejściowym błędzie ponawia próbę z rosnącym odstępem.
- **Historia.** Import godzinowy uzupełnia do czterech dat na cykl i zapisuje postęp. Brak pomiaru pozostaje luką. Przy trwałej luce integracja może przejść do późniejszych danych.
- **Bilans.** Gdy TAURON opublikuje pobór wcześniej niż oddanie, integracja porównuje dane ze wspólnego okresu. Przy podsumowaniu dobowym uwzględnia godziny opublikowane dla obu kierunków.

## Migracja z v2.7.3 lub wersji 3.0.0-local

1. Zrób pełną kopię zapasową Home Assistant. Wydania v2.7.3 i v3.0.0 używają tej samej wersji wpisu konfiguracji. Kopia sprzed aktualizacji pozwala przywrócić razem pliki integracji, ustawienia i historię.
2. Jeśli HACS zarządza poprzednim repozytorium, wyłącz jego automatyczne aktualizacje. Oba projekty instalują pliki w tym samym katalogu.
3. Pobierz **tauron_amiplus.zip** z wydania. Zastąp cały dotychczasowy folder integracji folderem z archiwum. Po rozpakowaniu manifest powinien mieć ścieżkę `/config/custom_components/tauron_amiplus/manifest.json`. [Pobierz ZIP](https://github.com/dominik810/ha-tauron-amiplus/releases/latest/download/tauron_amiplus.zip)
4. Zachowaj istniejący wpis w **Ustawienia → Urządzenia i usługi** i uruchom ponownie Home Assistant. Po pierwszym odczycie otwórz znaną encję i sprawdź jej historię po obu stronach aktualizacji.

Ta ścieżka zachowuje domenę `tauron_amiplus`, identyfikatory encji i urządzenia oraz serie statystyczne `tauron_importer:`. Dotyczy instalacji skonfigurowanych przez interfejs HA. Stara konfiguracja YAML oraz ręczne akcje importu i czyszczenia pamięci podręcznej z v2 nie są obsługiwane w v3.

## Pierwsza instalacja

**Przez HACS.** W HACS otwórz menu **⋮ → Niestandardowe repozytoria**, wklej `https://github.com/dominik810/ha-tauron-amiplus` i wybierz typ **Integracja**. Pobierz **Tauron AMIplus PL** i uruchom ponownie Home Assistant. [Instrukcja repozytoriów niestandardowych HACS](https://www.hacs.xyz/docs/faq/custom_repositories/)

**Ręcznie.** Pobierz plik ZIP z wydania i rozpakuj folder `tauron_amiplus` do `/config/custom_components/`. Uruchom ponownie Home Assistant. [Najnowsze wydanie](https://github.com/dominik810/ha-tauron-amiplus/releases/latest)

Po instalacji wybierz **Ustawienia → Urządzenia i usługi → Dodaj integrację → Tauron AMIplus**. Zaloguj się danymi do eLicznika, wybierz licznik i interesujące Cię podsumowania. Login i hasło są zapisywane lokalnie we wpisie konfiguracji HA w `.storage/core.config_entries`. Ten plik oraz kopie zapasowe traktuj jak dane dostępowe.

## Zgodność i testy

Wydanie sprawdzono na **Home Assistant Core 2026.12.0** z Recorderem i bazą SQLite. Próg dla używanych mechanizmów ponawiania zapytań to Core 2025.12. Test migracji z v2.7.3 objął ciągłość historii encji, ręcznie zmienioną nazwę oraz ponowny import tych samych godzin bez duplikatów. Testy używają lokalnie odtworzonych odpowiedzi portalu.

W środowisku z HA Core i zależnościami Recordera uruchomisz testy regresji poleceniem `python -m unittest discover -s tests`. Jeśli zauważysz problem, podaj wersje HA i integracji oraz nazwę niedostępnego raportu. [Zgłoś problem](https://github.com/dominik810/ha-tauron-amiplus/issues)

## Autorstwo

Oryginalną integrację Tauron AMIplus opracował Piotr Machowski. Fork jest utrzymywany na koncie **dominik810** i korzysta z nieoficjalnego interfejsu eLicznika. Projekt jest niezależny od TAURON. [Licencja MIT](LICENSE)

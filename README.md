<img src="custom_components/tauron_amiplus/brand/icon.png" width="72" height="72" alt="">

# Tauron AMIplus dla Home Assistant

Sprawdź, ile energii dom pobrał z sieci, ile do niej oddał i jaki był bilans. Integracja czyta dane z portalu TAURON eLicznik, pokazuje je w polskich encjach i uzupełnia godzinowe statystyki w panelu Energia. Odczyty pojawiają się w rytmie publikacji raportów przez operatora.

To niezależny fork integracji **Piotra Machowskiego**, oparty na wersji **v2.7.3**. Wersja 3 przenosi pobieranie danych poza start Home Assistant i zachowuje identyfikatory używane przez poprzednią integrację. [Projekt źródłowy](https://github.com/PiotrMachowski/Home-Assistant-custom-components-Tauron-AMIplus) · [Wydania i pliki do pobrania](https://github.com/dominik810/ha-tauron-amiplus/releases)

## Co nowego w wersji 3.1.5

Przed pełnym logowaniem integracja sprawdza stronę eLicznika bez podawania danych konta. Prace serwisowe i niedostępność portalu powodują przerwę na co najmniej 3 godziny. Po restarcie integracja uwzględnia pozostały czas przerwy. Zwykłe odświeżanie nadal odbywa się co 12 godzin.

„Status usługi eLicznik” pokazuje wynik ostatniej kontroli. Atrybut `retry_at` wskazuje planowaną ponowną próbę po nieudanym odświeżeniu. „Ostatnie udane pobranie danych” pokazuje czas pobrania, a „Data profilu dobowego” dzień pomiaru. W czasie awarii dane z kopii mają atrybuty `cached: true` i `stale: true`. Nie używaj ich jako bieżących odczytów w automatyzacjach. Przy braku kopii pomiary pozostaną niedostępne do pierwszego udanego pobrania.

## Co zobaczysz w Home Assistant

| Dane | Jak je odczytać |
| --- | --- |
| Stan licznika poboru i oddania | Narastające wskazania licznika w kWh. Przy fotowoltaice oddanie oznacza energię wysłaną do sieci. |
| Pobór, oddanie i bilans | Podsumowania dobowe, miesięczne, roczne, za ostatnie 12 miesięcy oraz od wybranej daty. Dodatni bilans oznacza przewagę poboru, ujemny przewagę oddania. |
| Panel Energia | Godzinowe serie poboru i oddania oraz opcjonalne serie po zbilansowaniu. Dane strefowe zależą od raportów licznika. |
| Diagnostyka licznika | Taryfa, data profilu dobowego i liczba opublikowanych godzin poboru pozwalają sprawdzić, z jakiego dnia pochodzą odczyty. |

Zakres danych wybierzesz w opcjach integracji. Nazwy encji i formularze są dostępne po polsku i angielsku. Nazwy nadane ręcznie w Home Assistant mają pierwszeństwo.

## Pulpit Energia domu

Trzy widoki pokazują ostatni odczyt, porównanie poboru i oddania oraz miesięczne rozliczenie prosumenta. Kafelki Mushroom otwierają szczegóły encji, a wykres ApexCharts pokazuje siedmiodniową historię salda magazynu. Przy jednym liczniku pulpit sam dobiera encje.

Mobilny widok Home Assistant z danymi demonstracyjnymi. Kliknij zrzut, aby go powiększyć.

| Przegląd | Energia | Rozliczenie |
| --- | --- | --- |
| [<img src="dashboard/energia-domu/screenshots/przeglad.png" width="245" alt="Prognoza rachunku, profil dobowy i wykres salda magazynu">](dashboard/energia-domu/screenshots/przeglad.png) | [<img src="dashboard/energia-domu/screenshots/energia.png" width="245" alt="Pobór, oddanie i bilans dla różnych okresów">](dashboard/energia-domu/screenshots/energia.png) | [<img src="dashboard/energia-domu/screenshots/rozliczenie.png" width="245" alt="Magazyn prosumencki, składniki rachunku i warianty prognozy">](dashboard/energia-domu/screenshots/rozliczenie.png) |

[Instrukcja instalacji pulpitu](dashboard/energia-domu/README.md) · [Pobierz ZIP pulpitu](https://github.com/dominik810/ha-tauron-amiplus/releases/download/v3.1.5/energia-domu-dashboard.zip)

## Rachunek i magazyn prosumencki (od v3.1)

W **Ustawienia → Urządzenia i usługi → Tauron AMIplus → Konfiguruj** włącz **szacowanie faktury i magazynu**. Ten wariant obsługuje miesięczne faktury G11 w systemie opustów. Wybierz pierwszy dzień miesiąca po ostatniej fakturze oraz współczynnik 0,8 lub 0,7. Porównaj proponowane stawki netto, opłaty miesięczne i VAT ze swoją umową.

Saldo wpisuje się w kWh po zastosowaniu opustu, osobno dla każdego miesiąca oddania. Przykładowy zapis jednego wiersza to `2026-06=35,5`. Suma wierszy powinna odpowiadać saldu końcowemu ostatniej faktury. Puste pole oznacza start od zera. Dane rozliczeniowe są zapisywane lokalnie dla danego licznika.

| Nowa encja | Znaczenie |
| --- | --- |
| Magazyn prosumencki | Szacowane saldo po wykorzystaniu najstarszych kWh. Atrybuty podają pozostałą ilość i datę ważności każdej partii. |
| Pobór rozliczeniowy i Oddanie rozliczeniowe | Osobne miesięczne sumy po zbilansowaniu każdej godziny. |
| Energia do zapłaty | Pobór pozostający po wykorzystaniu dostępnego opustu, w kWh. |
| Szacowany rachunek za opublikowane dane | Kwota brutto za pełne opłaty stałe miesiąca i dotąd zmierzoną energię. Atrybuty pokazują sprzedaż, dystrybucję, netto i VAT. |
| Prognoza faktury na koniec miesiąca | Kwota brutto obliczona z tempa ostatnich 7 pełnych dni. Atrybuty zawierają również wariant 28-dniowy i faktyczną długość obu prób. |
| Przewidywany dzień wyczerpania magazynu | Dzień, w którym saldo może się wyczerpać w tym miesiącu, albo zaobserwowany dzień wyczerpania. Encja jest niedostępna, gdy dane nie wskazują daty. |

Obliczenia korzystają z pełnych dób czasu polskiego, również przy zmianie czasu. Integracja odtwarza historię z lokalnego archiwum i z Recordera, a brakujące profile z eLicznika pobiera partiami w tle. Atrybut `data_through` wskazuje ostatnią uwzględnioną datę. Przy luce rozliczenie zatrzymuje się na ostatnim ciągłym odczycie. Wewnętrzna luka lub opóźnienie przekraczające dwa dni wstrzymuje prognozę. Jeśli historyczna luka uniemożliwia zamknięcie miesiąca, można wznowić rozliczenie od salda potwierdzonego nowszą fakturą.

Ilość płatnej energii wpływa na sprzedaż, składnik zmienny sieciowy i opłatę jakościową. OZE i kogeneracja zależą od całego zbilansowanego poboru. Model faktury szacuje ilości w pełnych kWh i zaokrągla netto oraz VAT każdej pozycji do groszy. Bieżące saldo pokazuje ułamki kWh. Prognozy używają stawek z opcji. Po zmianie umowy lub korekcie faktury uaktualnij ustawienia.

## Jak działa wersja 3

- **Start HA.** Encje rejestrują się od razu. Pierwsze zapytanie do eLicznika rusza po uruchomieniu Home Assistant. Do uzyskania odpowiedzi encje mogą pokazywać stan „Niedostępny”.
- **Odświeżanie.** Integracja sprawdza portal co 12 godzin. W ramach jednego cyklu ponownie wykorzystuje pobrane raporty. Po przekroczeniu limitu czasu lub przejściowym błędzie połączenia kolejne próby następują po 2, 5, 15, 30, 60, 120 i maksymalnie 240 minutach. Inne błędy portalu są ponawiane po 30 minutach, potem coraz rzadziej, maksymalnie co 6 godzin. W diagnostyce sprawdzisz czas ostatniego udanego odczytu, etap ostatniego błędu i liczbę kolejnych nieudanych prób. Po odzyskaniu połączenia licznik niepowodzeń wraca do zera.
- **Limit logowań.** Szczegóły opisuje sekcja [Blokada „Portal ograniczył liczbę logowań”](#blokada-portal-ograniczył-liczbę-logowań).
- **Historia.** Import godzinowy uzupełnia do czterech dat na cykl (do ośmiu w pierwszym cyklu po przerwie trwającej co najmniej 36 godzin) i zapisuje postęp. Brak pomiaru pozostaje luką. Przy trwałej luce integracja może przejść do późniejszych danych.
- **Bilans.** Gdy TAURON opublikuje pobór wcześniej niż oddanie, integracja porównuje dane ze wspólnego okresu. Przy podsumowaniu dobowym uwzględnia godziny opublikowane dla obu kierunków.

## Blokada „Portal ograniczył liczbę logowań”

Wersja 3.1.5 ogranicza próby logowania dla wszystkich liczników tego samego konta w jednej instalacji HA. Są to ustawienia ochronne integracji. Rzeczywisty próg TAURONA może być inny.

| Mechanizm | Działanie |
| --- | --- |
| Odświeżanie | Co 12 godzin. Jeśli sesja jest aktywna, integracja używa jej ponownie. |
| Pełne logowania | Najwyżej 3 próby w ruchomym oknie 24 godzin, co najmniej godzina odstępu. Restart i zmiana opcji zachowują licznik. |
| Blokada portalu lub HTTP 429 | Przerwa na 12 godzin, po kolejnej blokadzie na 24 godziny. Dłuższy czas wskazany przez serwer ma pierwszeństwo. |
| Restart lub chwilowy błąd | HA może pokazać ostatni udany odczyt bez limitu wieku. Atrybuty `cached` i `last_success_at` wskazują kopię i czas odczytu. |

Integracja odczytuje kopię z 3.1.4, jeśli jest dostępna. W przypadku braku kopii pierwsza powstaje po udanym odczycie. Zmiana konta, licznika lub opcji unieważnia poprzednią kopię. Automatyzacje wymagające świeżych danych powinny sprawdzać atrybut `cached` i datę profilu.

Jeśli portal zgłosi blokadę, poczekaj z ręcznym logowaniem. Kolejna próba może wydłużyć blokadę. W diagnostyce `login.attempts_last_24h` podaje liczbę prób integracji, `login.blocked_until` koniec przerwy po blokadzie, a `login.next_login_allowed_at` najwcześniejszy dopuszczalny termin pełnego logowania. Puste pole oznacza brak ograniczenia. Faktyczne odświeżenie może nastąpić później.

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

Wydanie sprawdzono na **Home Assistant Core 2026.12.0** z Recorderem i bazą SQLite. Próg dla używanych mechanizmów ponawiania zapytań to Core 2025.12. Test migracji z v2.7.3 objął ciągłość historii encji, ręcznie zmienioną nazwę oraz ponowny import tych samych godzin bez duplikatów. Test odtwarzania po awarii korzysta z danych symulowanych. Sprawdza restart, wznowienie importu, rozliczenia i brak powtórzonych godzin w SQLite.

W środowisku z HA Core i zależnościami Recordera uruchomisz testy regresji poleceniem `python -m unittest discover -s tests`. Jeśli zauważysz problem, podaj wersje HA i integracji oraz nazwę niedostępnego raportu. [Zgłoś problem](https://github.com/dominik810/ha-tauron-amiplus/issues)

## Autorstwo

Oryginalną integrację Tauron AMIplus opracował Piotr Machowski. Fork jest utrzymywany na koncie **dominik810** i korzysta z nieoficjalnego interfejsu eLicznika. Projekt jest niezależny od TAURON. [Licencja MIT](LICENSE)

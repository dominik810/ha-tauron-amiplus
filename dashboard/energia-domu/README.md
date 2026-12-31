# Energia domu

Pulpit dla integracji Tauron AMIplus. Przy jednym liczniku automatycznie znajduje jego encje w lokalnym rejestrze Home Assistant, również po zmianie ich nazw lub identyfikatorów.

## Aktualizacja istniejącego pulpitu

Podmień plik `/config/www/energia-domu/energia-domu.js`. W ustawieniach zasobów zmień adres istniejącego modułu na `/local/energia-domu/energia-domu.js?v=3151` i odśwież przeglądarkę. Nie dodawaj drugiego zasobu. Jeśli portal jest niedostępny, na wszystkich trzech widokach pojawi się informacja o stanie usługi oraz czasie ostatniego pobrania, o ile istnieje kopia.

## Zrzuty ekranu

Mobilny widok Home Assistant z danymi demonstracyjnymi. Kliknij zrzut, aby go powiększyć.

| Przegląd | Energia | Rozliczenie |
| --- | --- | --- |
| [<img src="screenshots/przeglad.png" width="245" alt="Prognoza rachunku, profil dobowy i wykres salda magazynu">](screenshots/przeglad.png) | [<img src="screenshots/energia.png" width="245" alt="Pobór, oddanie i bilans dla różnych okresów">](screenshots/energia.png) | [<img src="screenshots/rozliczenie.png" width="245" alt="Magazyn prosumencki, składniki rachunku i warianty prognozy">](screenshots/rozliczenie.png) |

## Wymagania

Użyj integracji Tauron AMIplus 3.1.5 i zarejestruj w HA zasoby dwóch kart z HACS. Mushroom dostarcza kafelki i nagłówki, a ApexCharts rysuje historię salda magazynu. [Mushroom](https://github.com/piitaya/lovelace-mushroom) · [ApexCharts Card](https://github.com/RomRider/apexcharts-card)

Widoki energii działają również przy wyłączonym szacowaniu faktur. Aby korzystać z widoku rozliczeń, włącz szacowanie w opcjach integracji dla obsługiwanego licznika G11 w systemie opustów.

## Instalacja

1. Pobierz i rozpakuj [energia-domu-dashboard.zip](https://github.com/dominik810/ha-tauron-amiplus/releases/download/v3.1.5/energia-domu-dashboard.zip). Skopiuj folder `energia-domu` z katalogu `www` do `/config/www/` na swoim Home Assistant. Docelowa ścieżka pliku to `/config/www/energia-domu/energia-domu.js`. Jeśli po raz pierwszy tworzysz sam folder `/config/www`, uruchom ponownie HA.
2. W HA otwórz **Ustawienia → Pulpity → ⋮ → Zasoby**. W razie potrzeby włącz **Tryb zaawansowany** w profilu użytkownika. Dodaj zasób typu **Moduł JavaScript** z adresem `/local/energia-domu/energia-domu.js?v=3151`. Jeśli zarządzasz zasobami w YAML, dopisz ten sam URL z typem `module` do istniejącej listy `lovelace.resources`.
3. Odśwież stronę przeglądarki. Wybierz **Ustawienia → Pulpity → Dodaj pulpit**. Wybierz **Energia domu**, jeśli pojawia się wśród dostępnych pulpitów społeczności. Włącz pokazywanie w pasku bocznym.
4. Jeśli kreator nie wyświetla tej pozycji, utwórz **nowy pusty pulpit** o nazwie **Energia domu**. Otwórz w nim **Edytuj pulpit → ⋮ → Edytor konfiguracji źródłowej**, zastąp jego zawartość całym plikiem `dashboard.yaml` z paczki i zapisz. Wybierz tylko nowo utworzony pulpit.
5. Otwórz **Przegląd**. Dotknięcie wartości na kafelku otwiera szczegóły encji. Przy kilku licznikach pulpit wyświetli dostępne identyfikatory urządzeń. Dodaj wybrany identyfikator jako `device_id` pod `strategy` w konfiguracji pulpitu, na tym samym poziomie wcięcia co `type`.

## Co znajdziesz na pulpicie

- **Przegląd** pokazuje prognozę faktury, szacowany koszt za opublikowane dane z pełnymi miesięcznymi opłatami stałymi, saldo magazynu i dzień wyczerpania. Zestawienie dobowe podaje daty pomiarów, a wykres korzysta z ostatnich siedmiu dni historii salda zapisanej przez Recorder. Po włączeniu tej encji historia zbiera się stopniowo.
- **Energia** zestawia pobór, oddanie i bilans dla każdego okresu. Dodatni bilans oznacza przewagę poboru. Po włączeniu encji okresu od wybranej daty w integracji pojawia się także ten okres. Na końcu są oba stany licznika, taryfa, data odczytu i liczba godzin poboru.
- **Rozliczenie** pokazuje energię po bilansowaniu godzinowym, kWh do zapłaty, pozostałe partie opustu z terminami ważności, składniki rachunku i warianty prognozy z 7 oraz 28 dni. Obok wariantu widać faktyczną liczbę dni wykorzystanych do obliczeń.

Moduł korzysta z rejestru encji dostępnego w przeglądarce HA. Karty wyświetlają bieżące stany i atrybuty. Symbol „—” oznacza brak dostępnej wartości. Dla dnia wyczerpania może to oznaczać, że w bieżącym miesiącu nie przewiduje się wyczerpania zapasu.

Jeżeli HA pokazuje błąd strategii, sprawdź adres zasobu i odśwież aplikację. Jeśli zgłasza brak `mushroom-template-card` lub `apexcharts-card`, sprawdź zasoby tych dwóch kart.

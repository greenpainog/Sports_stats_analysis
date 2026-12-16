import { describe, expect, it } from 'vitest'
import { BASKETNEWS, REPORT_URLS, popupFeatures, reportUrl, teamReportUrl } from './injuries.js'

describe('the league report', () => {
  it('opens the league report, else Basketnews', () => {
    expect(reportUrl('euroleague')).toBe(REPORT_URLS.euroleague)
    expect(reportUrl('eurocup')).toBe(BASKETNEWS)
  })
})

describe("each team's part of the report", () => {
  // Our 2026-27 EuroLeague names -> Basketnews's anchors on the report page.
  const ours = {
    'Anadolu Efes Istanbul': 'anadolu-efes-istanbul', 'Armani Olimpia Milan': 'armani-olimpia-milan',
    'Besiktas Fuzul Istanbul': 'besiktas-istanbul', 'Crvena Zvezda Meridianbet Belgrade': 'crvena-zvezda-meridianbet',
    'Dubai Basketball': 'dubai-basketball', 'FC Barcelona': 'bar%C3%A7a', 'FC Bayern Munich': 'fc-bayern-munich',
    'Fenerbahce Tarfin Istanbul': 'fenerbahce-beko-istanbul', 'Hapoel IBI Tel Aviv': 'hapoel-ibi-tel-aviv',
    'Kosner Baskonia Vitoria-Gasteiz': 'kosner-baskonia', 'LDLC ASVEL Villeurbanne': 'ldlc-asvel-villeurbanne',
    'Maccabi Rapyd Tel Aviv': 'maccabi-rapyd-tel-aviv', 'Olympiacos Piraeus': 'olympiacos',
    'Panathinaikos AKTOR Athens': 'panathinaikos', 'Paris Basketball': 'paris-basketball',
    'Partizan Mozzart Bet Belgrade': 'partizan-mozzart-bet', 'Real Madrid': 'real-madrid',
    'Valencia Basket': 'valencia-basket', 'Virtus Bologna': 'virtus-bologna', 'Zalgiris Kaunas': 'zalgiris-kaunas',
  }

  it('links every EuroLeague team to its table', () => {
    for (const [name, anchor] of Object.entries(ours)) {
      expect(teamReportUrl('euroleague', name)).toBe(`${REPORT_URLS.euroleague}#${anchor}`)
    }
  })

  it('falls back to the whole report, and has none for other leagues', () => {
    expect(teamReportUrl('euroleague', 'New Club')).toBe(REPORT_URLS.euroleague)
    expect(teamReportUrl('greek_league', 'Panathinaikos AKTOR Athens')).toBeNull()
  })

  it('opens a popup centred on the window', () => {
    expect(popupFeatures({ screenX: 100, screenY: 50, outerWidth: 1520, outerHeight: 960 }))
      .toBe('popup,width=720,height=760,left=500,top=150')
  })
})

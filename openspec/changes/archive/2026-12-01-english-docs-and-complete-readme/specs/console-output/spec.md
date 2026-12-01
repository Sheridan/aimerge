# console-output — delta

## ADDED Requirements

### Requirement: Service console text is English
Every service line aimerge prints itself — run announcements, selection lines, warnings,
banners, error text and path hints — SHALL be English regardless of the configured
`language`. Only LLM-authored text and the declared bilingual layer of prompts, tier labels
and reply vocabulary follow that setting. A service line SHALL NOT mix languages by
embedding a localized fragment in an otherwise English sentence.

#### Scenario: Capped-answer banner under a Russian setting
- **WHEN** a classified answer is truncated in console output while `language: ru`
- **THEN** the banner and the artifact path it names are printed in English

#### Scenario: Skipped declaration warning
- **WHEN** a line in an operator tier-declaration file is skipped and reported while
  `language: ru`
- **THEN** the warning names the accepted atom syntax in English terms and keeps the file
  path and line number unchanged

#### Scenario: LLM text still follows the setting
- **WHEN** `language: ru` and the agent reports an incident analysis
- **THEN** the model-authored text is Russian while the surrounding service lines stay
  English, as they do at `language: en`

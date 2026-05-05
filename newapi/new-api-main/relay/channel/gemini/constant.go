package gemini

var ModelList = []string{
	// stable version
	"gemini-1.5-pro", "gemini-1.5-pro-002", "gemini-1.5-pro-latest",
	"gemini-1.5-flash", "gemini-1.5-flash-002", "gemini-1.5-flash-latest",
	"gemini-1.5-flash-8b", "gemini-1.5-flash-8b-latest",
	"gemini-2.0-flash-exp", "gemini-2.0-pro-exp-02-05",
	// latest version
	"gemini-flash-latest", "gemini-flash-lite-latest", "gemini-pro-latest",
	// preview version
	"gemini-2.0-flash-thinking-exp-01-21",
	"gemini-3-pro-preview", "gemini-3-flash-preview", 
	// embedding models
	"gemini-embedding-001", "text-embedding-004",
	// imagen models
	"imagen-3.0-generate-001", "imagen-3.0-fast-generate-001",
	// other models
	"aqa",
}

var SafetySettingList = []string{
	"HARM_CATEGORY_HARASSMENT",
	"HARM_CATEGORY_HATE_SPEECH",
	"HARM_CATEGORY_SEXUALLY_EXPLICIT",
	"HARM_CATEGORY_DANGEROUS_CONTENT",
	//"HARM_CATEGORY_CIVIC_INTEGRITY", This item is deprecated!
}

var ChannelName = "google gemini"

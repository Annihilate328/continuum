(function () {
  "use strict";

  window.RouteOwner = {
    of(route, section) {
      switch (route) {
        case "projects":
        case "project":
        case "plan":
        case "memory":
        case "git":
          return "projects";
        case "tasks":
        case "task":
        case "agent":
        case "agents":
        case "receipt":
          return "tasks";
        case "approvals":
          return "approvals";
        case "home":
          switch (section) {
            case "collaboration":
            case "activity":
            case "delivery":
            case "network":
            case "run-watch":
            case "run-record":
              return "tasks";
          }
          break;
      }

      return "home";
    },
  };
})();

import { useState, useEffect } from 'react'

import Typography from '@mui/material/Typography';
import Box from '@mui/material/Box';
import useMediaQuery from '@mui/material/useMediaQuery';
import { useTheme } from '@mui/material/styles';
import Link from '@mui/material/Link';
import Header from './components/layouts/Header'
import Chat from './components/Chat'
import Sidebar from './components/layouts/Sidebar';
import { Message } from "./types/models";


import api, { setAccessKey } from './api';
import AccessKeyDialog from './components/AccessKeyDialog';

function Copyright() {
  return (
    <Typography
      variant="body2"
      align="center"
      sx={{
        color: 'text.secondary',
      }}
    >
      {'Copyright © '}
      <Link color="inherit" href="https://kansaraparth.com/">
        Parth Kansara
      </Link>{' '}
      {new Date().getFullYear()}.
    </Typography>
  );
}


function App() {
  const [topics, setTopics] = useState([]);
  const [selectedItem, setSelectedItem] = useState('');
  const [topic, setTopic] = useState('');
  const [chatHistory, setChatHistory] = useState<Message[]>([]);
  // Phones and narrow windows: chat list moves into a slide-out drawer.
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));
  const [drawerOpen, setDrawerOpen] = useState(false);
  // The API asks for an access key (APP_ACCESS_KEY); prompt for it once and keep it in this browser.
  const [needKey, setNeedKey] = useState(false);


  useEffect(() => {
      console.log("Reloading App.jsx....")
      loadData()
  }, [])

  const cleanUp = () => {
    setChatHistory([]);
    api.delete('/context');
  }

  const loadData = () => {
    cleanUp();
    
    let resp = api.get('/chat-history')
      .then((resp) => {
        const data = resp.data;
        if (data) {
          console.log("Topics loaded from chat-history", data.history);
          if (data.history.length > 0) {
            setTopics(data.history);
            setSelectedItem(data.history[0].sessionId);
          } else {
            // No chats yet: start one so the first message has a session to save to.
            api.post('/add-new').then((res) => {
              setTopics([{ topic: res.data.topic, sessionId: res.data.sessionId }] as any);
              setSelectedItem(res.data.sessionId);
            });
          }
        }
      })
      .catch((error) => {
        console.log("Failed to load the topics from chat-history", error);
        if (error?.response?.status === 401) setNeedKey(true);
        if (error?.response?.status === 503) alert('The assistant API has no access key yet: set APP_ACCESS_KEY on the Railway service.');
      })
      .finally(() => {
        console.log("Request completed...");
      })
  }

  const submitKey = (key: string) => {
    setAccessKey(key);
    setNeedKey(false);
    loadData();
  }

  const keyDialog = <AccessKeyDialog open={needKey} onSubmit={submitKey} />;

  const handleActiveFlag = (selectedItem: string, selectedTopic: string) => {
    setSelectedItem(selectedItem);
    setTopic(selectedTopic);
    cleanUp();
    setDrawerOpen(false);
  }

  if (isMobile) {
    return (
      <Box sx={{ display: 'flex', flexDirection: 'column', height: '100dvh', width: '100%', overflow: 'hidden' }}>
        {keyDialog}
        <Header onMenuClick={() => setDrawerOpen(true)} />
        <Sidebar selectedItem={selectedItem}
          topics={topics}
          selectedTopic={topic}
          handleActiveFlag={handleActiveFlag}
          reloadTopics={loadData}
          mobile
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
        />
        <Box sx={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
          <Chat
            setTopics={setTopics}
            selectedItem={selectedItem}
            chatHistory={chatHistory}
            setChatHistory={setChatHistory}
            mobile
          />
        </Box>
      </Box>
    )
  }

  return (
    <>
      {keyDialog}
      <Header></Header>
      {/* <Container fixed> */}
        <br/>
        <Box sx={{ display: 'flex', flexGrow: 1, overflow: 'hidden' }}>

          <Sidebar selectedItem={selectedItem} 
            topics={topics}
            selectedTopic={topic}
            handleActiveFlag={handleActiveFlag}
            reloadTopics={loadData}
             />
          <Box sx={{ width: '80%', overflow: 'hidden' }}>    
            <Chat
              setTopics={setTopics}
              selectedItem={selectedItem}
              chatHistory={chatHistory}
              setChatHistory={setChatHistory}
            />
          </Box>
        </Box>
        <Box sx={{ my: 4 }}><Copyright /></Box>

      {/* </Container> */}
    </>
  )
}

export default App
